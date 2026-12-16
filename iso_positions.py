"""Best-effort read of original file starts. Never use these to extract data."""
from pathlib import Path
from udf_writer import BLOCK, align


def number(data, offset, width=4):
    if offset+width>len(data):
        raise ValueError
    return int.from_bytes(data[offset:offset+width], 'little')


def original_lbas(path, cancelled=lambda:False):
    result = {}
    size = Path(path).stat().st_size
    with open(path,'rb') as stream:
        budget = 128*1024*1024

        def read(block, length=BLOCK):
            nonlocal budget
            budget -= length
            if budget<0 or cancelled() or block*BLOCK+length>size:
                raise ValueError
            stream.seek(block*BLOCK)
            return stream.read(length)

        def record(name,pos,length):
            if length and pos*BLOCK+length<=size:
                result.setdefault(name.casefold(),pos)

        visited=set()

        def iso_dir(prefix,pos,length,wide):
            if pos in visited:
                return
            visited.add(pos)
            data=read(pos,length)
            i=0
            while i<len(data):
                n=data[i]
                if not n:
                    i=align(i+1,BLOCK)
                    continue
                row=data[i:i+n]
                i+=n
                raw=row[33:33+row[32]]
                if raw in (b'\0',b'\1'):
                    continue
                name=prefix+raw.decode('utf-16-be' if wide else 'ascii').split(';')[0]
                start=number(row,2)+row[1]
                length=number(row,10)
                if row[25]&2:
                    iso_dir(name+'/',start,length,wide)
                else:
                    record(name,start,length)

        def udf():
            anchor=read(256)
            if number(anchor,0,2)!=2:
                return False
            base=number(anchor,20)
            parts={}
            logical=None
            for j in range(min(64,number(anchor,16)//BLOCK)):
                desc=read(base+j)
                kind=number(desc,0,2)
                if kind==8:
                    break
                if kind==5:
                    parts[number(desc,22,2)]=number(desc,188)
                if kind==6:
                    logical=desc
            if not logical or number(logical,212)!=BLOCK:
                return False
            maps={}
            offset=440
            for k in range(min(32,number(logical,268))):
                item=logical[offset:]
                offset+=item[1]
                if item[0]==1:
                    maps[k]=parts[number(item,4,2)]
                elif item[5:28].startswith(b'*UDF Metadata Partition'):
                    base=parts[number(item,38,2)]
                    meta=read(base+number(item,40))
                    ads=descriptors(meta)
                    maps[k]=base+number(ads,4)
            def address(buf,i):
                return maps[number(buf,i+8,2)]+number(buf,i+4)
            fs=read(address(logical,248))
            def walk(prefix,buf,i):
                loc=address(buf,i)
                if loc in visited:
                    return
                fe=read(loc)
                mode=number(fe,34,2)&7
                length=number(fe,56,8)
                if not length:
                    return
                ads=descriptors(fe)
                if mode==3:
                    if fe[27]!=4:
                        return
                    data=ads
                elif mode in (0,1):
                    if number(ads,0)>>30:
                        return
                    start=address(ads,0) if mode else maps[number(buf,i+8,2)]+number(ads,4)
                    if fe[27]==5:
                        record(prefix,start,length)
                        return
                    if fe[27]!=4 or number(ads,0)<length:
                        return
                    data=read(start,length)
                else:
                    return
                visited.add(loc)
                p=0
                while p+38<=len(data) and number(data,p,2)==257:
                    a=p+38+number(data,p+36,2)
                    b=a+data[p+19]
                    if b>a and not data[p+18]&12:
                        name=data[a+1:b].decode('utf-16-be' if data[a]==16 else 'latin1')
                        walk(prefix+name+('/' if data[p+18]&2 else ''),data,p+20)
                    p=align(b,4)
            walk('',fs,400)
            return True

        def descriptors(fe):
            tag=number(fe,0,2)
            base={261:176,266:216}[tag]
            return fe[base+number(fe,base-8):][:number(fe,base-4)]

        try:
            if size<257*BLOCK or not udf():
                root=None
                for i in range(16,80):
                    d=read(i)
                    if d[1:6]!=b'CD001' or d[0]==255:
                        break
                    if d[0]==1 or (d[0]==2 and d[88:90]==b'%/'):
                        root=d
                if root:
                    iso_dir('',number(root,158),number(root,166),root[0]==2)
        except (ValueError,KeyError,IndexError,RecursionError,OSError,OverflowError):
            pass
    return result
