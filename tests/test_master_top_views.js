// Exercise the actual page scripts against the newly generated release, without network access.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const data=JSON.parse(fs.readFileSync('docs/data/master_top_views.json'));
const node=()=>({classList:{toggle(){}},setAttribute(){},querySelectorAll(){return []},innerHTML:'',textContent:'',value:''});
async function test(page){
  const html=fs.readFileSync('docs/master-top-'+page+'.html','utf8');
  const nodes=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],node()]));
  nodes.pin=node();
  const dom={getElementById:id=>nodes[id],addEventListener(){},querySelectorAll(){return []}};
  const sandbox={document:dom,console,location:{hash:''},setInterval(){},fetch:async()=>({ok:true,json:async()=>data})};
  sandbox.window=sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync('docs/master-top-live.js','utf8'),sandbox);
  if(page==='thresholds'){
    Object.entries({threshold:0,ix:-1,measure:'ret',test:'all',window:63}).forEach(([k,v])=>nodes[k].value=v);
  }
  const code=html.split('<script>')[1].split('</script>')[0];
  vm.runInContext(code,sandbox);
  await sandbox.refreshDailyViews();
  assert.equal(nodes.liveMsg.textContent,'');
  assert.ok(nodes.liveBox.innerHTML.includes(data.daily.asof));
  assert.ok(nodes.liveBox.innerHTML.includes(data.daily.score.toFixed(2)));
  assert.ok(nodes.range.textContent.includes(data.daily.completeThrough));
  const feed=data.daily.feed;
  if(feed.target_session>data.daily.asof){
    assert.ok(nodes.liveBox.innerHTML.includes(feed.target_session));
    assert.ok(nodes.liveBox.innerHTML.includes('两版评分均待补'));
    assert.equal(data.daily.recent[0].day,data.daily.asof);
    assert.ok(!data.daily.recent.some(row=>row.day===feed.target_session));
  }
  const list=page==='events'?nodes.tableArea:nodes.grid;
  assert.ok(list.innerHTML.includes('<tbody>'));
  assert.doesNotMatch(list.innerHTML,/undefined|NaN/);
  if(page==='events'){
    assert.equal(list.innerHTML.split('data-it=').length-1,data.groups.length);
  }else{
    assert.equal(list.innerHTML.split('data-id=').length-1,3*data.records.filter(x=>x.first).length);
    assert.doesNotMatch(nodes.chart.innerHTML,/undefined|NaN|Infinity/);
    assert.ok(nodes.readout.innerHTML.includes('标普'));
    const fresh=structuredClone(data);
    const hit=structuredClone(fresh.records.at(-1));
    hit.day=fresh.ds.at(-1);
    hit.available=0;
    for(const ix of hit.idx){
      ix.path=[0];ix.observedEnd=hit.day;ix.periods={5:null,10:null,21:null,63:null};
    }
    fresh.records.push(hit);
    sandbox.openStudy(fresh);
    assert.match(nodes.chart.innerHTML,/等待下一交易日/);
    assert.doesNotMatch(nodes.chart.innerHTML,/undefined|NaN|Infinity/);
    assert.equal(nodes.slider.disabled,true);
    nodes.choice.value='0';
    nodes.choice.onchange();
    assert.equal(nodes.slider.disabled,false);
  }
  console.log(page, data.daily.asof, 'loaded');
}
Promise.all(['events','thresholds'].map(test)).catch(e=>{console.error(e);process.exitCode=1});
