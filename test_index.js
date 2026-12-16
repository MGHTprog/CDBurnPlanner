const fs=require('node:fs'),assert=require('node:assert'),vm=require('node:vm')
for(let i=0;i<2;i++){
 const page=fs.readFileSync('build/index'+i+'.html','utf8')
 const el=()=>({children:[],value:'',append(...x){this.children.push(...x)},replaceChildren(){this.children=[]},scrollIntoView(){}})
 const tags={}
 const document={getElementById:id=>tags[id]??=el(),createElement:el}
 document.getElementById('catalog').textContent=page.match(/application\/json">([\s\S]*?)<\/script>/)[1]
 vm.runInNewContext(page.match(/<script>([\s\S]*?)<\/script>/)[1],{document})
 tags.scope.value='all'; tags.query.value='1.zip'; tags.query.oninput()
 assert.equal(tags.list.children.length,1)
 const row=tags.list.children[0].children
 if(!i){assert(tags.notice.textContent.includes('请插入第 2 张盘'));assert(!row[1].href);assert(!tags.notice.hidden)}
 else {assert.equal(decodeURIComponent(row[2].href),'../data/归档/1.ZIP');assert(tags.notice.hidden)}
 tags.query.value='笔记';tags.query.oninput()
 if(!i)assert(tags.list.children[0].children[2].href.endsWith('%20%23%25.txt'))
}
console.log('search, switching discs and links OK')

