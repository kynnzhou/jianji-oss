'use strict';
// 正式浏览器包 + 隔离应答：覆盖同一挂载点换态、主题、智能视图和图谱坐标。
const assert = require('node:assert/strict');
const { chromium, expect } = require('@playwright/test');
const { openRealPage, REAL_HOST } = require('./_fixture.cjs');
const user = { id:'u', name:'林舟', role:'admin', status:'active' };
const notebooks = [{ id:'b', name:'随笔' }];
const notes = [['杭州','散步'],['散步']].map((tags,i) => ({id:'n'+i, title:'湖边'+i, notebookId:'b',
  content:'雨停了。', tags, createdAt:Date.now(), updatedAt:Date.now()}));
const ok = data => ({ status:200, body:{ok:true,...data} });
function respond(path) {
  if (path === '/api/stats/year') return ok({ notes:8, chars:15000, activeDays:2, topMonth:2,
    months:[0,6,2,...Array(9).fill(0)], topTags:[], topNotebooks:[{name:'甲',count:6},{name:'乙',count:2}] });
  if (path === '/api/templates') return ok({items:[{id:'t',name:'<春日>',charLen:8}]});
  if (path === '/api/templates/t') return ok({template:{name:'<春日>',content:'雨后的植物园'}});
  if (path === '/api/trash') return ok({items:[{id:'old',title:'旧稿',deletedAt:Date.now()-28*86400000}]});
  if (path === '/api/graph') return ok({nodes:notes.map(n=>({id:n.id,title:n.title,degree:1})),edges:[['n0','n1']]});
  return ok({user, users:[user], notes, notebooks, items:[]});
}
async function test(browser) {
  const { page, errors, context, calls } = await openRealPage(browser,`https://${REAL_HOST}`,respond,{width:1440});
  page.setDefaultTimeout(4500);
  const $ = s => page.locator(s);
  await page.emulateMedia({reducedMotion:'reduce'});
  await $('.note-item[data-id=n0]').click();
  await page.evaluate(()=>{toggleSyncPanel($('#connState'));closeSyncPanel();closeSyncPanel()});
  await page.evaluate(()=>openWrapped(2026));
  await expect($('#wrappedBody')).not.toContainText('加载中');
  await expect($('.wrap-bar.peak .lbl')).toHaveText('2');
  assert.equal(await $('.wrap-bar .bar').first().evaluate(el=>el.offsetHeight),0);
  assert.deepEqual(await $('.wrap-rank').evaluateAll(ns=>ns.map(n=>parseFloat(getComputedStyle(n,'::before').width)).map(Math.round)),[98,33]);
  await $('.wrap-bar').nth(1).click();
  await expect($('#wrappedBody h4 small')).toHaveText('2 月 · 6 篇');
  await $('#btnWrappedClose').click();
  await page.evaluate(()=>{
    applyTheme('dark'); $('#reviewModal').hidden=false;
    renderReview({days:[{day:fmtDate(new Date()),count:9}],totalChars:52,totalNotes:9,today:[],random:[]});
  });
  await expect($('.hm-cell')).toHaveCount(371);
  assert.equal(await $('.hm-cell').evaluateAll(ns=>new Set(ns.map(n=>getComputedStyle(n).backgroundColor)).size),2);
  await $('.hm-cell').last().click();
  await expect($('.hm-legend')).toContainText('9 篇');
  await $('#btnReviewClose').click();
  await page.evaluate(()=>openTemplateModal());
  await expect($('#tplList')).not.toContainText('加载中');
  await $('#tplList [data-act=edit]').click();
  await expect($('#tplName')).toHaveValue('<春日>');
  await $('#btnTplClose').click();
  await page.evaluate(()=>openTrashModal());
  await expect($('.trash-item .soon')).toContainText('2 天');
  await $('[data-act=sel-all]').click();
  await expect($('.trash-cb')).toBeChecked();
  await $('[data-act=purge-sel]').click();
  await expect($('.ui-dlg')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect($('#trashModal')).toBeVisible();
  assert.ok(!calls.some(c=>c.method==='DELETE'));
  await $('#btnTrashClose').click();
  await page.evaluate(()=>{smartViews=[{id:'v',name:'江南采风',mode:'board',include:['杭州','散步','空列']}];svOpen('v')});
  await expect($('.sv-col')).toHaveCount(3);
  await expect($('.sv-card')).toHaveCount(2);
  await expect($('.sv-col[data-tag=杭州] .sv-card')).toHaveCount(1);
  await $('[data-sv-mode=table]').click();
  await $('#svGroupSw').click();
  await expect($('.sv-tgroup')).toHaveCount(2);
  await $('.sv-tgroup').first().click();
  await expect($('.sv-t')).toHaveCount(1);
  await $('.sv-tgroup').first().click();
  await expect($('.sv-t')).toHaveCount(2);
  for (const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:700});
    assert.ok(await $('.sv-head').evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.querySelector('b').offsetHeight<40));
  }
  await $('[data-sv-mode=board]').click();
  // 不能只数目标列卡片：旧布局在拖拽中横移，可能实际拖走相邻的 n1。
  const target = $('.sv-col[data-tag=空列]');
  await $('.sv-card[data-note-id=n0]').dragTo(target);
  // n0 还带有「散步」，按既有首个匹配列规则归入散步，其他标签不丢。
  assert.deepEqual(await page.evaluate(()=>noteById('n0').tags), ['散步','空列']);
  await expect($('.sv-col[data-tag=散步] [data-note-id=n0]')).toHaveCount(1);
  await $('.sv-card[data-note-id=n1]').dragTo(target);
  await expect(target.locator('.sv-card')).toHaveCount(1);
  await expect(target.locator('[data-note-id=n1]')).toHaveCount(1);
  assert.deepEqual(await page.evaluate(()=>noteById('n1').tags), ['空列']);
  await $('#svBack').click();
  await page.setViewportSize({width:320,height:568});
  await page.evaluate(()=>openAccountCenter('about'));
  await expect($('#tab-about')).toBeInViewport({ratio: .95});
  await $('#btnUserClose').click();
  await page.evaluate(()=>openImportCenter());
  assert.equal(await $('#importBox').evaluate(el=>getComputedStyle(el).overflowY),'auto');
  await expect($('#btnImportCancel')).toBeInViewport();
  await $('#importSources .import-source').last().click();
  await $('#btnImportCancel').click();
  await page.setViewportSize({width:1440,height:900});
  await page.evaluate(()=>openGraph());
  const point = await page.evaluate(()=>{
    const g=graphState, rect=g.canvas.getBoundingClientRect();
    cancelAnimationFrame(g.raf);
    const n=g.nodes[1];
    return {center:[g.tx,g.ty], expected:[rect.width/2,rect.height/2], x:rect.left+g.tx+n.x*g.scale,y:rect.top+g.ty+n.y*g.scale};
  });
  assert.deepEqual(point.center,point.expected);
  await page.mouse.click(point.x,point.y);
  await expect($('#graphCanvas')).toHaveCount(0);
  await expect($('.note-item[data-id=n1]')).toHaveClass(/active/);
  assert.deepEqual(errors,[]);
  await context.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  try {await test(browser); console.log('LAKE_TOOLS_OK');} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
