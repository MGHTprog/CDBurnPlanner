"""Read data extents directly. Copy the original image, patch only supported descriptors."""
from pathlib import Path
from struct import pack, pack_into
from binascii import crc_hqx
from bisect import bisect_right
from iso_positions import number as u
from udf_writer import BLOCK as B, align, sectors, START, UNIT
import disc_planner as dp


def both(n):
    return pack('<I',n)+pack('>I',n)


def retag(buf):
    n=u(buf,10,2)
    if n>B-16:
        raise ValueError('UDF 描述符长度异常')
    pack_into('<H',buf,8,crc_hqx(buf[16:16+n],0))
    buf[4]=0
    buf[4]=sum(buf[:16])&255
    return buf


class Disc:
    def __init__(self,path,cancel=lambda:False):
        self.path=Path(path)
        self.label=self.path.name
        self.cancel=cancel
        self.stat=self.path.stat()
        self.blocks=self.stat.st_size//B
        self.names=[]
        self.lengths=[]
        self.starts=[]
        self.dirs=set()
        self.refs={}
        self.iso_extents=set()
        self.locked=set()
        self.reason=''
        self.volumes=[]
        self.boot=set()
        self.native=False
        self.imapi=False
        self.kind=''
        self.budget=256<<20
        self.limit=self.blocks
        self.floor=0
        self.udf_end=None
        self.reserved=[]
        with self.path.open('rb') as self.src:
            try:
                descriptors=[]
                for k in range(16,min(self.blocks,96)):
                    d=self.read(k)
                    if d[1:6]!=b'CD001' or d[0]==255:
                        break
                    if d[0]==0:
                        self.boot.add(u(d,71))
                        boot=self.read(u(d,71))
                        self.boot.add(u(boot,40))
                        for off in range(64,B,32):
                            if boot[off]==136:
                                self.boot.add(u(boot,off+8))
                    if d[0] in (1,2):
                        descriptors.append((k,d))
                        self.volumes.append(k)
                udf=self.blocks>256 and u(self.read(256),0,2)==2 and any(
                    self.read(i)[1:6] in (b'NSR02',b'NSR03') for i in range(16,min(self.blocks,96)))
                if udf:
                    self.kind='UDF'
                    self.udf()
                if descriptors:
                    self.kind=self.kind+' + ISO9660' if udf else 'ISO9660'
                    primary=max(descriptors,key=lambda pair:pair[1][88:90]==b'%/')[0]
                    for k,d in descriptors:
                        if u(d,128,2)!=B:
                            raise ValueError('非 2048 字节逻辑块')
                        self.iso(d,k==primary and not udf)
                if not self.kind:
                    raise ValueError('未识别的 ISO 目录结构')
                # Hidden secondary namespaces may own extents absent from the displayed tree.
                visible=set(zip(self.starts,self.lengths))
                for start,length in self.iso_extents-visible:
                    if length:
                        self.reserved.append((start,start+sectors(length)))
                if self.read(0)[510:512]==b'\x55\xaa' or self.read(1)[:8]==b'EFI PART':
                    self.reason='含硬盘分区表，仅支持原样另存'
                if self.stat.st_size%B:
                    self.reason='尾部包含非整扇区数据，仅支持原样另存'
            except (ValueError,KeyError,IndexError,RecursionError,OverflowError) as exc:
                if not self.names:
                    raise ValueError(f'无法完整读取镜像目录：{exc}') from exc
                self.reason='目录结构复杂，列表可能不完整，仅支持原样另存'
        self.sizes=list(map(sectors,self.lengths))
        self.reserved.sort()
        protected=iter(self.reserved)
        current=next(protected,None)
        protected_end=0
        prior=None
        prev=None
        for i in sorted(range(len(self.starts)),key=self.starts.__getitem__):
            a=self.starts[i]
            if not self.sizes[i]:
                self.locked.add(i)
                continue
            b=a+self.sizes[i]
            if prior is not None and a<prior:
                self.locked.update((prev,i))
            if prior is None or b>prior:
                prior,prev=b,i
            while current and current[0]<b:
                protected_end=max(protected_end,current[1])
                current=next(protected,None)
            if a<protected_end or any(a<=p<b for p in self.boot):
                self.locked.add(i)
            if not a or a<self.floor or b>self.blocks or (self.udf_end and b>self.udf_end):
                self.locked.add(i)
        if self.reason:
            self.locked.update(range(len(self.names)))
        self.first=max(self.floor,min((a for i,a in enumerate(self.starts) if i not in self.locked),default=0))
        if self.native or self.imapi or not self.udf_end:
            self.first=max([self.floor]+[b for a,b in self.reserved if b<=self.first])
        self.media=next((k for k in ('CD','DVD','DVD-9','BD25','BD50','BD100','BD128')
                         if dp.PRESETS[k][0]>=self.blocks),'原大小')
        self.set_media(self.media)

    def set_media(self,media):
        self.limit=self.blocks if media=='原大小' else dp.PRESETS[media][0]
        self.stop=self.limit
        if self.imapi:
            self.stop=self.mirror_start+(self.limit-self.blocks)//UNIT*UNIT
        elif self.native:
            self.stop=(self.limit-self.tail)//UNIT*UNIT
        elif self.udf_end:
            self.stop=min(self.limit,self.udf_end)
        self.signature=(self.limit,tuple(zip(self.names,self.lengths)))

    def read(self,block,length=B):
        if self.cancel():
            raise InterruptedError('已取消')
        self.budget-=length
        if self.budget<0 or block<0 or length<0 or block*B+length>self.stat.st_size:
            raise ValueError('镜像目录超出范围')
        self.src.seek(block*B)
        data=self.src.read(length)
        if len(data)!=length:
            raise ValueError('目录读取不完整')
        return data

    def add(self,name,start,length,locked=False):
        if locked or not length:
            self.locked.add(len(self.names))
        self.names.append(name)
        self.starts.append(start)
        self.lengths.append(length)

    def iso(self,d,display):
        seen=set()
        self.floor=max(self.floor,18)
        for offset in (140,144,148,152):
            loc=int.from_bytes(d[offset:offset+4],'little' if offset<148 else 'big')
            if loc:
                self.reserved.append((loc,loc+sectors(u(d,132))))
        if u(d,80)>self.blocks:
            self.reason="卷长度超过镜像，仅支持原样另存"
        def visit(prefix,block,length):
            if block in seen:
                return
            seen.add(block)
            data=self.read(block,length)
            self.reserved.append((block,block+sectors(length)))
            i=0
            while i<len(data):
                n=data[i]
                if not n:
                    i=align(i+1,B)
                    continue
                row=data[i:i+n]
                offset=block*B+i
                i+=n
                raw=row[33:33+row[32]]
                if raw in (b'\x00',b'\x01'):
                    continue
                name=prefix+raw.decode('utf-16-be' if d[88:90]==b'%/' else 'latin1').split(';')[0]
                start=u(row,2)+row[1]
                size=u(row,10)
                if row[25]&2:
                    if display:
                        self.dirs.add(name)
                    visit(name+'/',start,size)
                else:
                    if row[1] or row[26] or row[27] or row[25]&128:
                        self.reason='多段或交错 ISO 文件，仅支持原样另存'
                    if display:
                        self.add(name,start,size)
                    self.iso_extents.add((start,size))
                    self.refs.setdefault((start,size),[]).append(('iso',offset+2))
        visit('',u(d,158),u(d,166))

    def udf(self):
        anchor=self.read(256)
        base=u(anchor,20)
        physical={}
        for j in range(min(64,u(anchor,16)//B)):
            desc=self.read(base+j)
            tag=u(desc,0,2)
            if tag==8:
                break
            if tag==5:
                physical[u(desc,22,2)]=u(desc,188)
                self.udf_end=u(desc,188)+u(desc,192)
            if tag==6:
                logical=desc
        if len(physical)!=1 or 'logical' not in locals() or u(logical,212)!=B:
            raise ValueError('不支持的 UDF 分区')
        self.floor=next(iter(physical.values()))
        backup=u(anchor,28)
        if (b'IMAPI' in logical and base==32 and self.floor==288 and backup==self.udf_end
                and u(logical,268)==1 and 263<=self.blocks-backup<=320
                and u(self.read(64),84)==backup-self.floor
                and all(u(self.read(k),0,2)==2 for k in range(backup+6,self.blocks))):
            self.imapi=True
            self.mirror_start=backup
            self.tail=self.blocks-backup
        maps={}
        mirrors={}
        off=440
        def ads(fe):
            p={261:176,266:216}[u(fe,0,2)]
            return p+u(fe,p-8),u(fe,p-4)
        for i in range(min(32,u(logical,268))):
            m=logical[off:]
            off+=m[1]
            if m[0]==1:
                maps[i]=physical[u(m,4,2)]
            elif m[5:28].startswith(b'*UDF Metadata Partition'):
                part=physical[u(m,38,2)]
                for is_copy,loc in enumerate((u(m,40),u(m,44))):
                    if loc==0xffffffff:
                        continue
                    fe=self.read(part+loc)
                    p,n=ads(fe)
                    if n!=8:
                        raise ValueError('非连续元数据分区')
                    start=part+u(fe,p+4)
                    self.reserved.append((part+loc,start+sectors(u(fe,p))))
                    if not is_copy:
                        maps[i]=start
                    else:
                        mirrors[i]=start
                        self.udf_end=min(self.udf_end,part+loc)
                        if (b'*CDBurnPlanner' in logical and part==START and base==32
                            and start==part+loc+UNIT and self.blocks==u(anchor,28)+288):
                            self.native=True
                            self.mirror_start=part+loc
                            self.tail=self.blocks-self.mirror_start
        def address(data,offset):
            return maps[u(data,offset+8,2)]+u(data,offset+4)
        visited=set()
        def walk(prefix,data,offset):
            loc=address(data,offset)
            part=u(data,offset+8,2)
            fe=self.read(loc)
            self.reserved.append((loc,loc+1))
            mode=u(fe,34,2)&7
            length=u(fe,56,8)
            p,n=ads(fe)
            if fe[27]==5:
                if mode not in (0,1) or not length:
                    self.add(prefix,0,length,True)
                    return
                pieces=[]
                total=0
                step=8 if mode==0 else 16
                chain=set()
                while True:
                    if loc in chain:
                        raise ValueError("循环分配描述符")
                    chain.add(loc)
                    more=None
                    for j in range(p,p+n,step):
                        count=u(fe,j)
                        if count>>30==3:
                            more=maps[part]+u(fe,j+4)
                            break
                        if count>>30:
                            raise ValueError('稀疏 UDF 文件')
                        source=maps[part if mode==0 else u(fe,j+8,2)]
                        start=source+u(fe,j+4)
                        if source!=self.floor or (pieces and start!=pieces[0][0]+total//B):
                            raise ValueError('碎片化 UDF 文件')
                        pieces.append((start,loc,j+4))
                        total+=count
                    if more is None:
                        break
                    loc=more
                    fe=self.read(loc)
                    self.reserved.append((loc,loc+1))
                    if u(fe,0,2)!=258:
                        raise ValueError('无效 UDF 延续记录')
                    p,n=24,u(fe,20)
                if not pieces or total!=length:
                    raise ValueError('UDF 数据长度异常')
                start=pieces[0][0]
                self.add(prefix,start,length)
                refs=self.refs.setdefault((start,length),[])
                for _,block,j in pieces:
                    refs.append(('udf',block,j))
                    if part in mirrors:
                        refs.append(('udf',block+mirrors[part]-maps[part],j))
                return
            if fe[27]!=4 or loc in visited:
                return
            visited.add(loc)
            if mode==3:
                buf=fe[p:p+n]
            else:
                if u(fe,p)<length:
                    raise ValueError('多段目录')
                block=maps[part if mode==0 else u(fe,p+8,2)]+u(fe,p+4)
                buf=self.read(block,length)
                self.reserved.append((block,block+sectors(length)))
            j=0
            while j+38<=len(buf) and u(buf,j,2)==257:
                a=j+38+u(buf,j+36,2)
                b=a+buf[j+19]
                if b>a and not buf[j+18]&12:
                    name=prefix+buf[a+1:b].decode('utf-16-be' if buf[a]==16 else 'latin1')
                    if buf[j+18]&2:
                        self.dirs.add(name)
                        name+='/'
                    walk(name,buf,j+20)
                j=align(b,4)
        walk('',self.read(address(logical,248)),400)

    def output_blocks(self,starts):
        end=max([0]+[a+n for a,n in zip(starts,self.sizes)])
        if self.imapi:
            return self.blocks+align(max(0,end-self.mirror_start),UNIT)
        return max(self.blocks,align(end,UNIT)+self.tail if self.native else end)

    def validate(self,starts):
        if len(starts)!=len(self.starts):
            raise ValueError('文件清单长度不一致')
        if starts==self.starts:
            return
        if self.reason:
            raise ValueError(self.reason)
        end=0
        last_changed=False
        blocked=sorted(self.reserved+[(k,k+1) for k in self.boot])
        edges=[]
        for a,b in blocked:
            if self.native and a>=self.mirror_start:
                continue
            if edges and edges[-1][1]>=a:
                edges[-1]=(edges[-1][0],max(b,edges[-1][1]))
            else:
                edges.append((a,b))
        for i in sorted(range(len(starts)),key=starts.__getitem__):
            a=starts[i]
            b=a+self.sizes[i]
            changed=a!=self.starts[i]
            if changed and (i in self.locked or a<self.first or b>self.stop):
                raise ValueError('文件超出可移动范围或已锁定：'+self.names[i])
            if not self.sizes[i]:
                continue
            if a<end and (changed or last_changed):
                raise ValueError('文件区重叠，请调整落点')
            end=max(end,b)
            last_changed=changed
            j=bisect_right(edges,(b-1,float('inf')))-1
            if changed and j>=0 and edges[j][1]>a:
                raise ValueError('目标位置包含目录、引导或元数据，请更换落点')
        if self.output_blocks(starts)>self.limit:
            raise ValueError('镜像超出所选盘型容量')

    def save(self,out,starts,progress=lambda current,total:None,cancel=lambda:False):
        self.validate(starts)
        def check():
            if cancel():
                raise InterruptedError('已取消另存')
        def unchanged():
            st=self.path.stat()
            if (st.st_size,st.st_mtime_ns,st.st_ino)!=(self.stat.st_size,self.stat.st_mtime_ns,self.stat.st_ino):
                raise ValueError('原镜像已变化，请重新打开')
        unchanged()
        changed=[i for i,x in enumerate(starts) if x!=self.starts[i]]
        count=self.output_blocks(starts) if changed else self.blocks
        shift=count-self.blocks if self.native or self.imapi else 0
        total=count*B if changed else self.stat.st_size
        with self.path.open('rb') as src:
            def copy(at,size,blank=False,verify=False):
                src.seek(at)
                while size:
                    check()
                    n=min(size,4<<20)
                    data=bytes(n) if blank else src.read(n)
                    if len(data)!=n:
                        raise ValueError('源镜像读取不完整')
                    if verify:
                        if data.count(0)!=n:
                            raise ValueError('目标区域包含未知数据，为保留原镜像结构已停止。请更换落点。')
                    else:
                        out.write(data)
                        progress(out.tell(),total)
                    size-=n
            if not changed:
                copy(0,total)
                unchanged()
                return
            # Validate every destination against the original allocated ranges.
            owned=sorted((self.starts[i],self.starts[i]+self.sizes[i]) for i in changed)
            moves=sorted((starts[i],starts[i]+self.sizes[i],self.starts[i]) for i in changed)
            boundary=self.mirror_start if self.native or self.imapi else self.blocks
            k=0
            for a,b,_ in moves:
                b=min(b,boundary)
                while a<b:
                    while k<len(owned) and owned[k][1]<=a:
                        k+=1
                    if k<len(owned) and owned[k][0]<=a:
                        a=owned[k][1]
                    else:
                        stop=min(b,owned[k][0]) if k<len(owned) else b
                        copy(a*B,(stop-a)*B,verify=True)
                        a=stop
            # Stream from the source even for swaps. Vacated file sectors become zeros.
            cuts={0,count,boundary,boundary+shift}
            for a,b in owned:
                cuts.update((a,b))
            for a,b,_ in moves:
                cuts.update((a,b))
            cuts=sorted(cuts)
            j=k=0
            for a,b in zip(cuts,cuts[1:]):
                while j<len(moves) and moves[j][1]<=a:
                    j+=1
                while k<len(owned) and owned[k][1]<=a:
                    k+=1
                n=(b-a)*B
                if j<len(moves) and moves[j][0]<=a:
                    copy((moves[j][2]+a-moves[j][0])*B,n)
                elif (k<len(owned) and owned[k][0]<=a) or (boundary<=a<boundary+shift) or (not (self.native or self.imapi) and a>=boundary):
                    copy(0,n,True)
                else:
                    copy((a-shift if a>=boundary else a)*B,n)

            def patch(block,changes):
                src.seek(block*B)
                buf=bytearray(src.read(B))
                for offset,value in changes.items():
                    pack_into('<I',buf,offset,value)
                out.seek((block+(shift if block>=boundary else 0))*B)
                out.write(retag(buf))
            updates={}
            for i in changed:
                check()
                old=self.starts[i]
                for ref in self.refs[old,self.lengths[i]]:
                    if ref[0]=='iso':
                        out.seek(ref[1])
                        out.write(both(starts[i]))
                    else:
                        _,block,offset=ref
                        updates.setdefault(block,set()).add((offset,starts[i]-old))
            for block,changes in updates.items():
                src.seek(block*B)
                buf=src.read(B)
                patch(block,{p:u(buf,p)+delta for p,delta in changes})
            if count!=self.blocks:
                for loc in self.volumes:
                    out.seek(loc*B+80)
                    out.write(both(count))
            if shift and self.imapi:
                backup=self.mirror_start
                length=backup+shift-self.floor
                for loc in [256,*range(backup+6,self.blocks)]:
                    patch(loc,{12:loc if loc==256 else loc+shift,28:backup+shift})
                for j in range(6):
                    fields={12:backup+shift+j}
                    if j==3:
                        fields[192]=length
                    patch(backup+j,fields)
                patch(35,{192:length})
                patch(64,{84:length})
            elif shift:
                backup=self.blocks-288
                partition=count-288-START
                mirror=boundary+shift-START
                for loc in (256,self.blocks-257,self.blocks-1):
                    patch(loc,{12:loc if loc==256 else loc+shift,28:backup+shift})
                for base in (32,backup):
                    for j in range(6):
                        fields={12:base+j+(shift if base==backup else 0)}
                        if j==2:
                            fields[490]=mirror
                        if j==3:
                            fields[192]=partition
                        patch(base+j,fields)
                patch(64,{88:partition})
                patch(boundary,{12:mirror,220:mirror+UNIT})
            out.seek(0,2)
            if out.tell()!=total:
                raise ValueError('镜像长度错误')
            check()
            unchanged()
