"""Offline whole-set catalog and per-volume manifests."""
import csv
import hashlib
import json
import zlib
from datetime import date, datetime
from pathlib import Path
from udf_writer import BLOCK, START

PAGE = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'">
<title>光盘文件搜索</title>
<style>
*{box-sizing:border-box}body{background:#f1f5fb;color:#193354;font:15px/1.6 "Microsoft YaHei",sans-serif;margin:5vh auto;padding:0 4%;max-width:1150px}
header,nav,.row{display:flex;align-items:center;gap:14px;justify-content:space-between;flex-wrap:wrap}
h1{font-size:26px}#current{color:#215bcf;font-weight:bold}
nav,main{background:white;padding:18px;border:1px solid #dae3f2;border-radius:14px}
input,button,a,select{font:inherit;border-radius:8px;padding:9px 14px;border:1px solid #ccdaec;color:#124cab;background:white}
input{flex:1;min-width:180px;color:#183650}button,a{cursor:pointer;text-decoration:none}button:disabled{opacity:.45;cursor:default}
a{background:#215bd5;color:white}#notice{padding:14px;background:#fff4ce;border-radius:8px;color:#744300}
.row{border-bottom:1px solid #e6edf5;padding:14px 4px}.details{flex:1;min-width:180px;overflow-wrap:anywhere}
small,#summary{color:#5b708e}strong{display:block;font-size:16px}footer{text-align:center;padding:15px}footer span{margin:0 16px}
</style>
<header><h1>光盘文件搜索</h1><div id="current"></div></header>
<nav><input id="query" placeholder="输入文件名或路径，例如 1.ZIP" autofocus type="search"><select id="scope"><option value="all">整套光盘</option><option value="local">仅本盘</option></select></nav>
<p id="summary"></p><p id="notice" role="status" hidden></p>
<main id="list"></main><footer><button id="prev">上一页</button><span id="page"></span><button id="next">下一页</button></footer>
<script id="catalog" type="application/json">__DATA__</script>
<script>
'use strict';
const $=id=>document.getElementById(id);
const {here,volumes,items}=JSON.parse($('catalog').textContent);
const disc=i=>'第 '+(i+1)+' 张盘 · '+volumes[i];
$('current').textContent='当前为'+disc(here);
let matches=[],page=0;
function promptDisc(i,path){
 $('notice').hidden=false;
 $('notice').textContent='请插入'+disc(i)+'，再打开该盘的 _INDEX/index.html 查找 '+path;
 $('notice').scrollIntoView({block:'nearest'});
}
function search(){
 const q=$('query').value.trim().toLowerCase().replaceAll('\\','/');
 matches=items.filter(([i,path])=>($('scope').value==='all'||i===here)&&path.toLowerCase().includes(q));
 $('summary').textContent='共 '+volumes.length+' 张盘 · '+items.length+' 个文件　匹配 '+matches.length+' 个';
 $('notice').hidden=true;
 if(matches.length===1&&matches[0][0]!==here)promptDisc(matches[0][0],matches[0][1]);
 page=0; render();
}
function render(){
 const list=$('list');list.replaceChildren();
 const count=Math.max(1,Math.ceil(matches.length/50));
 if(!matches.length)list.textContent='未找到文件，请检查关键词或切换到整套光盘。';
 for(const [i,path,size] of matches.slice(page*50,page*50+50)){
  const row=document.createElement('div'),info=document.createElement('div'),title=document.createElement('strong'),sub=document.createElement('small');
  row.className='row';info.className='details';title.textContent=path.split('/').pop();
  sub.textContent=disc(i)+' · '+size.toLocaleString()+' 字节 · '+path;
  info.append(title,sub);row.append(info);
  if(i===here){
   const url='../'+path.split('/').map(encodeURIComponent).join('/');
   const folder=document.createElement('a');folder.textContent='本盘 · 所在目录';folder.href=url.slice(0,url.lastIndexOf('/')+1);
   const file=document.createElement('a');file.textContent='打开文件';file.href=url;
   row.append(folder,file);
  }else{
   const btn=document.createElement('button');btn.textContent='请插入第 '+(i+1)+' 张盘';btn.onclick=()=>promptDisc(i,path);row.append(btn);
  }
  list.append(row);
 }
 $('prev').disabled=page===0;$('next').disabled=page>=count-1;$('page').textContent=(page+1)+' / '+count;
}
$('query').oninput=$('scope').onchange=search;
$('prev').onclick=()=>{page--;render()};$('next').onclick=()=>{page++;render()};search();
</script></html>"""


def catalog_page(here,volumes,items):
    data=json.dumps(dict(here=here,volumes=volumes,items=items),ensure_ascii=False,separators=(',',':'))
    return PAGE.replace('__DATA__',data.replace('<',r'\u003c'))


def parse_date(text,optional=False):
    text=text.strip().replace('-','')
    if not text:
        return '' if optional else date.today().strftime('%Y%m%d')
    if len(text)!=8 or not text.isascii() or not text.isdigit():
        raise ValueError('请按 YYYYMMDD 输入日期')
    try:
        datetime.strptime(text,'%Y%m%d')
    except ValueError:
        raise ValueError('日期无效，请检查年月日')
    return text


class Catalog:
    def __init__(self,folder,manifest,info):
        self.folder=Path(folder)
        self.entries=list(manifest)
        self.names=[path for _,path,_ in manifest]
        self.crcs=[0]*len(manifest)
        self.hashes=[hashlib.sha256() for _ in manifest] if info['sha'] else []
        self.files={}
        here,volumes=info['here'],info['volumes']
        volume=volumes[here]
        self.add('index.html',catalog_page(here,volumes,info['items']))
        self.add('disc_info.json',json.dumps(dict(volume=volume,disc=here+1,discs=len(volumes),
            volumes=volumes,media=info['media'],capacity_bytes=info.get('capacity'),file_count=len(manifest),bytes=sum(x[2] for x in manifest),
            burn_date=info['burn'],reburn_date=info['reburn'] or None,udf='2.50',
            checksums=['CRC32']+(['SHA256'] if self.hashes else [])),ensure_ascii=False,indent=2))
        self.add('readme.txt',info['note'])
        for key,prefix in [('burn','BurnDate'),('reburn','ReBurnDate')]:
            if info[key]:
                self.add(prefix+info[key]+'.txt',info[key]+'\r\n')
        with (self.folder/'files.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(['盘号','盘内路径','字节'])
            writer.writerows((here+1,path,size) for _,path,size in manifest)
        self.add('files.csv')
        for name,data in self.checks():
            self.add(name,data)
        if info['icon']:
            icon=Path(info['icon'])
            self.entries.append((icon,'disc.ico',icon.stat().st_size))
            self.add('autorun.inf','[autorun]\r\nicon=disc.ico\r\n',root=True)

    def add(self,name,data=None,root=False):
        file=self.folder/name
        if data is not None:
            file.write_bytes(data.encode('utf-8'))
        self.files[name]=len(self.entries)
        self.entries.append((file,('' if root else '_INDEX/')+name,file.stat().st_size))

    def checks(self):
        yield 'check.txt','; CRC32  (disc root)\r\n'+''.join(
            f'{name} {crc:08X}\r\n' for name,crc in zip(self.names,self.crcs))
        if self.hashes:
            yield 'SHA256SUMS.txt',''.join(f'{h.hexdigest()}  {name}\n' for name,h in zip(self.names,self.hashes))

    def feed(self,i,data):
        if i<len(self.names):
            self.crcs[i]=zlib.crc32(data,self.crcs[i])
            if self.hashes:
                self.hashes[i].update(data)

    def finalize(self,stream,image):
        # Fill fixed-width checksum slots in the temporary image before publishing.
        for name,text in self.checks():
            node=image.files[self.files[name]]
            data=text.encode('utf-8')
            if len(data)!=node.size:
                raise ValueError('校验清单长度发生变化')
            stream.seek((START+node.start)*BLOCK)
            stream.write(data)
        stream.seek(0,2)
