/* One daily release for both research pages. All dates shown are actual observations. */
(() => {
  const id = key => document.getElementById(key);
  const num = n => n.toFixed(2);
  const date = s => /^\d{4}-\d{2}-\d{2}$/.test(s);
  const workflow = 'https://github.com/galbbb2772/market-indicators-v1/actions/workflows/master_top_v218.yml';
  const clock = t => new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',
    day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(t));
  let lastRead=0, ticket=0, checked='';
  function pending(s,asof) {
    const t=s.target_session||s.index_session;
    const due=Date.now()>=Date.parse(s.next_check_utc);
    if(due)return s.next_session+' 已收盘，等待新一轮检查。当前评分截至 '+asof+'。';
    if(s.status==='aligned' && t===asof)return '';
    const missing=[s.index_session<t?'标普收盘':'',(s.stock_session||s.breadth_session)<t?'全市场个股日线':''].filter(Boolean);
    return t+' 已收盘，等待'+(missing.join('和')||'数据核对')+'。当前评分截至 '+asof+'，系统将自动补查。';
  }
  window.masterTopPending=pending;
  function show(d) {
    const change=d.score-d.previous;
    const previousLabel=d.recent.length>1 && Math.abs(d.recent[1].score-d.previous)>.005
      ? '较前日重算分 '+num(d.previous)+'　' : '较前日 ';
    const message=pending(d.feed,d.asof);
    const waiting=d.missingFrom || message;
    const prices=d.feed.pending_prices||{};
    const pendingLine=Object.keys(prices).length?'<div style="margin-top:12px">'+d.feed.target_session+
      ' 收盘　'+[['标普 500','^GSPC'],['纳综','^IXIC'],['道指','^DJI']].map(([name,k])=>
      name+' '+(Number.isFinite(prices[k])?num(prices[k]):'待补')).join('　')+'</div>':'';
    const stale=Date.now()-Date.parse(d.checked)>30*3600000;
    const notice=[d.missingFrom?'三指数行情待补，历史统计截至 '+d.completeThrough:'',
      message,
      stale?'最近一次检查已超过 30 小时，请查看运行记录':''].filter(Boolean).join(' · ');
    const box=id('liveBox'), keep=id('pbDetails')?.open || location.hash==='#pbDetails';
    box.innerHTML=(waiting?'<div class="mt-warn" style="padding-bottom:12px;font-weight:600">'+notice+pendingLine+'</div>':'')+
      '<div class="mt-title"><div class="mt-score"><b>'+d.asof+' · 美股收盘</b><strong>'+num(d.score)+
      '</strong><small>三因子　'+previousLabel+(change>0?'+':'')+num(change)+'</small></div>'+
      '<div class="mt-score"><b>原版 PB　'+num(d.pb)+'</b><small>'+(d.pbTriggered?'已触发':'未触发')+
      '　广度覆盖 '+num(d.coverage*100)+'%</small></div></div>'+
      '<div class="mt-levels">'+d.levels.map(l=>'<div class="'+(l.above?'hit':'')+'"><b>'+l.level+
      ' 分</b><span>'+l.state+'</span><small>最近上穿 '+(l.last||'—')+'</small></div>').join('')+'</div>'+
      '<div class="mt-meta"><span class="'+((waiting||stale)?'mt-warn':'mt-ok')+'">'+(waiting?'评分与行情分日期显示':notice||'两版评分和三大指数已对齐')+
      '</span><span>最近检查 '+clock(d.checked)+' 北京时间</span><span>个股日线截至 '+(d.feed.stock_session||d.asof)+'</span><a href="'+workflow+'">运行记录 ↗</a></div>'+
      '<details id="pbDetails"'+(keep?' open':'')+'><summary>原版 PB 触发条件与两版每日记录</summary>'+
      '<div style="margin:8px 0">PB 参考线 '+d.pbThreshold+' 分　·　指数距高点不超过 5% '+(d.topGate?'已满足':'未满足')+
      '　·　广度分 ≥75 '+(d.hlGate?'已满足':'未满足')+'。下方保留每日首次记录，延迟入库日单独标记。历史研究采用修订后序列。</div>'+
      '<div class="mt-history">'+(d.feed.target_session>d.asof?'<span class="mt-warn">'+d.feed.target_session+'　两版评分均待补</span>':'')+d.recent.map(r=>'<span>'+r.day+(r.kind?.includes('delayed')?'（延迟）':'')+
      '<span style="min-width:0">三因子 '+num(r.score)+'　PB '+num(r.pb)+'</span></span>').join('')+'</div></details>';
    box.hidden=false;
  }
  async function refresh(expected) {
    const seq=++ticket;
    lastRead=Date.now();
    try {
      const res=await fetch('./data/master_top_views.json?v='+Date.now(),{cache:'no-store'});
      if(!res.ok) throw Error('HTTP '+res.status);
      const data=await res.json(),d=data.daily;
      if(seq!==ticket)return;
      if(!date(d.asof)||data.ds.at(-1)!==d.completeThrough||!Number.isFinite(d.score)||
        (expected&&expected!==d.asof)||d.levels.length!==4||!d.recent.length||d.recent[0].day!==d.asof)throw Error('date');
      if(d.checked<checked)throw Error('older');
      if(window.openStudy && d.checked!==checked){
        window.openStudy(data);
        id('research').hidden=false;
        id('range').textContent=data.ds[0]+' — '+d.completeThrough+'　·　'+data.ds.length.toLocaleString('en-US')+' 个交易日';
      }
      show(d);checked=d.checked;
      id('liveMsg').textContent='';
    }catch(error){
      console.warn('Daily view unavailable',error);
      id('liveMsg').textContent='两页数据尚未同步，'+(checked?'保留上次成功加载的结果。':'请稍后刷新。');
    }
  }
  window.refreshDailyViews=refresh;
  document.addEventListener('DOMContentLoaded',()=>{
    if(window.openStudy){
      id('liveRefresh').onclick=()=>refresh();
      refresh();
    }
    const poll=()=>{
      if(document.visibilityState!=='visible'||Date.now()-lastRead<5*60000)return;
      if(window.openStudy)refresh();
      else if(!id('refresh').disabled)id('refresh').click();
    };
    document.addEventListener('visibilitychange',poll);
    setInterval(poll,15*60000);
  });
})();
