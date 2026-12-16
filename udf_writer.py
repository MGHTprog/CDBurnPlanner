"""Standalone, read-only-media UDF 2.50 image builder (ECMA-167 descriptors).

All offsets in descriptors are byte offsets. Volume addresses are absolute,
file data uses partition 0, directory and ICB addresses use metadata map 1.
"""
import binascii
from datetime import datetime, timezone
from pathlib import Path
from stat import S_ISREG
from struct import pack, pack_into
from uuid import uuid4

BLOCK = 2048
START = 288
UNIT = 32
CHARSET = b'\0OSTA Compressed Unicode'.ljust(64,b'\0')
ZERO = bytes(BLOCK)


def align(n, unit):
    return (n+unit-1)//unit*unit


def sectors(n):
    return (n+BLOCK-1)//BLOCK


def put(buf, offset, data):
    if offset+len(data)>len(buf):
        raise ValueError('UDF 字段长度超限')
    buf[offset:offset+len(data)] = data


def fields(buf, offset, fmt, *values):
    pack_into('<'+fmt,buf,offset,*values)


def tag(buf, ident, loc):
    body = memoryview(buf)[16:]
    fields(buf,0,'HHBBHHHI',ident,3,0,0,1,binascii.crc_hqx(body,0),len(body),loc)
    buf[4] = sum(buf[:16]) & 255
    return buf


def entity(name,suffix=b''):
    return b'\0'+name.ljust(23,b'\0')+suffix.ljust(8,b'\0')


IMPL = entity(b'*CDBurnPlanner',b'\x06')
DOMAIN = entity(b'*OSTA UDF Compliant',b'\x50\x02\x02')
UDF_SUFFIX = b'\x50\x02\x06'


def cs0(name):
    if all(ord(c)<256 for c in name):
        return b'\x08'+name.encode('latin1')
    return b'\x10'+name.encode('utf-16-be')


def dstring(name,size):
    encoded = cs0(name)
    if not name or len(encoded)>=size:
        raise ValueError('UDF 卷名为空或过长')
    return encoded.ljust(size-1,b'\0')+bytes([len(encoded)])


def timestamp(t):
    return pack('<HH8B',0x1000,t.year,t.month,t.day,t.hour,t.minute,t.second,
                t.microsecond//10000,t.microsecond//100%100,t.microsecond%100)


def address(size,pos,partition=1,uid=0):
    return pack('<IIHHI',size,pos,partition,0,uid)


class Node:
    def __init__(self,name,parent,uid,source=None):
        self.name = name
        self.parent = parent or self
        self.uid = uid
        self.source = source
        self.children = {}
        self.size = 0
        self.start = 0
        self.encoded = cs0(name)
        if len(self.encoded)>255:
            raise ValueError('镜像文件名过长：'+name)

    def fid(self,parent,loc):
        name = b'' if parent else self.encoded
        flags = 10 if parent else (2 if self.source is None else 0)
        b = bytearray(align(38+len(name),4))
        fields(b,16,'HBB',1,flags,len(name))
        put(b,20,address(BLOCK,self.icb,1,self.uid))
        put(b,38,name)
        return tag(b,257,loc)

    def directory(self):
        data = self.parent.fid(True,self.start)
        for child in self.children.values():
            data.extend(child.fid(False,self.start+len(data)//BLOCK))
        return data


# Long allocation descriptors have a 30-bit byte count. A continuation
# block covers the last extents of files larger than one ICB can describe.
EXTENT = (1<<30)-BLOCK
INLINE = (BLOCK-216)//16


def entry(loc,kind,uid,stamp,start,size,links=1):
    regular = kind==5
    ads = bytearray()
    if regular:
        for offset in range(0,size,EXTENT):
            ads.extend(address(min(EXTENT,size-offset),start+offset//BLOCK,0))
    else:
        if size>=1<<30:
            raise ValueError('单个目录或元数据区超过 1 GiB')
        ads.extend(pack('<II',size,start))
    continuation = b''
    if len(ads)>INLINE*16:
        cut = (INLINE-1)*16
        rest = ads[cut:]
        if len(rest)>BLOCK-24:
            raise ValueError('单个文件超过可支持的范围')
        aed = bytearray(24+len(rest))
        fields(aed,20,'I',len(rest))
        put(aed,24,rest)
        continuation = tag(aed,258,loc+1).ljust(BLOCK,b'\0')
        ads = ads[:cut]+address(0xc0000000|BLOCK,loc+1)
    b = bytearray(216+len(ads))
    fields(b,20,'H',4)
    fields(b,24,'HBB',1,0,kind)
    fields(b,34,'HIIIH',int(regular),0xffffffff,0xffffffff,0x35ad if kind==4 else 0x318c,links)
    fields(b,56,'QQQ',size,size,sectors(size))
    put(b,80,stamp*4)
    fields(b,128,'I',1)
    put(b,168,IMPL)
    fields(b,200,'QII',uid,0,len(ads))
    put(b,216,ads)
    return tag(b,266,loc).ljust(BLOCK,b'\0')+continuation


class Image:
    def __init__(self,label,files,limit,cancel=lambda:False,layout=None,report=None):
        self.cancel = cancel
        self.report = report
        files = list(files)
        self.stamp = timestamp(datetime.now(timezone.utc))
        self.label = label
        self.volume = dstring(label,128)
        self.set_id = dstring(uuid4().hex[:16].upper()+label,128)
        root = Node('',None,0)
        self.nodes = [root]
        self.files = []
        for i,(source,path,expected) in enumerate(files):
            if report:
                report('检查源文件',i+1,len(files),path)
            self.check()
            parent = root
            parts = path.split('/')
            for j,name in enumerate(parts):
                if name in ('','.','..') or '\\' in name or '\0' in name:
                    raise ValueError('无效镜像路径：'+path)
                last = j==len(parts)-1
                key = name.casefold()
                node = parent.children.get(key)
                if node is None:
                    node = Node(name,parent,len(self.nodes)+15,Path(source) if last else None)
                    self.nodes.append(node)
                    parent.children[key] = node
                elif last or node.source is not None:
                    raise ValueError('镜像内路径冲突：'+path)
                parent = node
            info = node.source.stat()
            if info.st_size!=expected or not S_ISREG(info.st_mode):
                raise ValueError('源文件已变化，请重新分盘：'+str(source))
            node.size, node.modified = expected,info.st_mtime_ns
            self.files.append(node)

        # First pass assigns partition-relative locations, without loading file data.
        cursor = 2
        for i,node in enumerate(self.nodes):
            self.check()
            if report:
                report('分配 UDF 扇区',i+1,len(self.nodes),node.name)
            node.icb = cursor
            cursor += 1
            if node.source is None:
                node.size = 40+sum(align(38+len(c.encoded),4) for c in node.children.values())
                node.start = cursor
                cursor += sectors(node.size)
            elif node.size>INLINE*EXTENT:
                cursor += 1
        self.meta = align(cursor,UNIT)
        if self.meta*BLOCK>=1<<30:
            raise ValueError('元数据超过当前单分区上限，请减少单盘文件数量')
        self.first = START+UNIT+self.meta
        self.stop = (limit-288-UNIT-self.meta)//UNIT*UNIT
        self.signature = (limit,tuple((path,size) for _,path,size in files))
        if layout and (layout[0]!=self.signature or len(layout[1])!=len(files)):
            raise ValueError('盘型、文件或索引已变化，请重新编辑 LBA 或清除布局。')
        # Keep manifest indices stable for checksums while writing in LBA order.
        self.order = list(range(len(files)))
        if layout:
            self.order.sort(key=lambda i:layout[1][i] if self.files[i].size else 0)
        cursor = UNIT+self.meta
        for i in self.order:
            node = self.files[i]
            node.start = layout[1][i]-START if layout and node.size else cursor
            if not isinstance(node.start,int) or node.start<cursor:
                raise ValueError('文件 LBA 重叠或侵入元数据区：'+files[i][1])
            cursor = node.start
            cursor += sectors(node.size)
        self.mirror = align(cursor,UNIT)
        self.partition = self.mirror+UNIT+self.meta
        self.backup = START+self.partition
        self.blocks = self.backup+288
        if self.blocks>limit:
            raise ValueError(f'镜像需 {self.blocks:,} 扇区，超出 {self.blocks-limit:,} 扇区，请增加预留后重新分盘。')

    def check(self):
        if self.cancel():
            raise InterruptedError('已取消生成')

    def vds(self,base):
        # Primary volume, implementation use, logical volume, physical partition.
        p = bytearray(512)
        put(p,24,dstring(self.label,32))
        fields(p,56,'HHHHII',1,1,2,3,1,1)
        put(p,72,self.set_id)
        put(p,200,CHARSET*2)
        put(p,376,self.stamp+IMPL)
        u = bytearray(512)
        put(u,20,entity(b'*UDF LV Info',UDF_SUFFIX)+CHARSET+self.volume)
        put(u,352,IMPL)
        logical = bytearray(510)
        put(logical,20,CHARSET+self.volume)
        fields(logical,212,'I',BLOCK)
        put(logical,216,DOMAIN+address(2*BLOCK,0))
        fields(logical,264,'II',70,2)
        put(logical,272,IMPL)
        fields(logical,432,'II',16*BLOCK,64)
        fields(logical,440,'BBHHBB',1,6,1,0,2,64)
        put(logical,450,entity(b'*UDF Metadata Partition',UDF_SUFFIX))
        fields(logical,482,'HHIIIIHB',1,0,0,self.mirror,0xffffffff,UNIT,UNIT,1)
        part = bytearray(512)
        fields(part,20,'H',1)
        put(part,24,entity(b'+NSR03'))
        fields(part,184,'III',1,START,self.partition)
        put(part,196,IMPL)
        out = bytearray(16*BLOCK)
        for i,(ident,b) in enumerate([(1,p),(4,u),(6,logical),(5,part),(7,bytearray(24))]):
            fields(b,16,'I',i)
            put(out,i*BLOCK,tag(b,ident,base+i))
        put(out,5*BLOCK,tag(bytearray(512),8,base+5))
        return out

    def anchor(self,loc):
        b = bytearray(512)
        fields(b,16,'IIII',16*BLOCK,32,16*BLOCK,self.backup)
        return tag(b,2,loc)

    def header(self):
        data = bytearray(START*BLOCK)
        for i,name in enumerate((b'BEA01',b'NSR03',b'TEA01'),16):
            put(data,i*BLOCK+1,name+b'\x01')
        put(data,32*BLOCK,self.vds(32))
        lv = bytearray(142)
        put(lv,16,self.stamp)
        fields(lv,28,'I',1)
        fields(lv,40,'Q',len(self.nodes)+16)
        fields(lv,72,'IIIIII',2,46,0,0,self.partition,self.meta)
        put(lv,96,IMPL)
        fields(lv,128,'IIHHH',len(self.files),len(self.nodes)-len(self.files),0x250,0x250,0x250)
        put(data,64*BLOCK,tag(lv,9,64))
        put(data,65*BLOCK,tag(bytearray(512),8,65))
        put(data,256*BLOCK,self.anchor(256))
        return data

    def metadata(self,base):
        yield entry(base,251 if base else 250,0,self.stamp,base+UNIT,self.meta*BLOCK)
        yield bytes((UNIT-1)*BLOCK)
        fs = bytearray(512)
        put(fs,16,self.stamp)
        fields(fs,28,'HHII',3,3,1,1)
        put(fs,48,CHARSET+self.volume+CHARSET+dstring(self.label,32))
        put(fs,400,address(BLOCK,2)+DOMAIN)
        yield tag(fs,256,0).ljust(BLOCK,b'\0')
        yield tag(bytearray(512),8,1).ljust(BLOCK,b'\0')
        for i,n in enumerate(self.nodes):
            self.check()
            if self.report:
                self.report('写入备用目录' if base else '写入主目录',i+1,len(self.nodes),n.name)
            if n.source is None:
                links = 1+sum(c.source is None for c in n.children.values())
                if links>65535:
                    raise ValueError('同一目录下的子目录数量过多')
                yield entry(n.icb,4,n.uid,self.stamp,n.start,n.size,links)
                yield n.directory().ljust(sectors(n.size)*BLOCK,b'\0')
            else:
                stamp = timestamp(datetime.fromtimestamp(n.modified/1e9,timezone.utc))
                yield entry(n.icb,5,n.uid,stamp,n.start,n.size)

    def write(self,out,progress=lambda current,total:None,feed=None):
        def pad_to(block):
            gap = block*BLOCK-out.tell()
            if not 0<=gap<=UNIT*BLOCK:
                raise ValueError('UDF 扇区位置不一致')
            out.write(bytes(gap))
        self.check()
        total = self.blocks*BLOCK
        out.write(self.header())
        progress(out.tell(),total)
        for chunk in self.metadata(0):
            out.write(chunk)
            progress(out.tell(),total)
        pad_to(START+UNIT+self.meta)
        for seq,index in enumerate(self.order,1):
            node = self.files[index]
            self.check()
            gap = (START+node.start)*BLOCK-out.tell()
            if gap and self.report:
                self.report('填充 LBA 空隙',seq,len(self.order),node.name)
            while gap>0:
                self.check()
                count = min(gap,4*1024*1024)
                out.write(bytes(count))
                gap -= count
                progress(out.tell(),total)
            if gap<0:
                raise ValueError('文件 LBA 与写入位置不一致')
            if self.report:
                self.report('写入文件',seq,len(self.order),node.name)
            with node.source.open('rb') as src:
                left = node.size
                while left:
                    self.check()
                    data = src.read(min(left,4*1024*1024))
                    if not data:
                        raise ValueError('源文件读取不完整：'+str(node.source))
                    if feed:
                        feed(index,data)
                    out.write(data)
                    left -= len(data)
                    progress(out.tell(),total)
                info = node.source.stat()
                if info.st_size!=node.size or info.st_mtime_ns!=node.modified:
                    raise ValueError('写入期间源文件发生变化：'+str(node.source))
            out.write(bytes(-node.size%BLOCK))
        pad_to(START+self.mirror)
        for chunk in self.metadata(self.mirror):
            out.write(chunk)
            progress(out.tell(),total)
        pad_to(self.backup)
        tail = bytearray(288*BLOCK)
        put(tail,0,self.vds(self.backup))
        for loc in (self.blocks-257,self.blocks-1):
            put(tail,(loc-self.backup)*BLOCK,self.anchor(loc))
        out.write(tail)
        if out.tell()!=total:
            raise ValueError('镜像大小校验失败')
        progress(total,total)

