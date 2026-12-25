'use strict';
// R77：真实页面 / 预编译组件，隔离数据，禁止写到用户实例。
const assert = require('node:assert/strict');
const { chromium, expect } = require('@playwright/test');
const { openRealPage, REAL_HOST, src } = require('./_fixture.cjs');
const origin = `https://${REAL_HOST}`;
const user = { id:'u', name:'林舟', role:'admin', status:'active' };
const title = '西湖清晨散步与摄影练习'.repeat(3);
const note = { id:'n', notebookId:'b', title, tags:['杭州','散步'], content:'日出。', createdAt:Date.now(), updatedAt:Date.now() };
const ok = data => ({status:200, body:{ok:true,...data}});
async function workspace(browser) {
  let count = 6, unavailable = false;
  const {page:p,context,errors,calls} = await openRealPage(browser,origin,path=>{
    if (path==='/api/import/preview') return ok({notes:count,warnings:[{message:'有 2 个附件未找到'}]});
    if (path==='/api/trash' && unavailable) return {status:503,body:{detail:'服务暂时不可用'}};
    return ok({user,users:[user],notes:[note],notebooks:[{id:'b',name:'随笔'}],items:[],configured:true});
  },{width:1440,init:'window.EventSource=class{addEventListener(){} close(){}}'});
  const $ = s=>p.locator(s), resize = (width,height)=>p.setViewportSize({width,height});
  p.setDefaultTimeout(4500);
  await p.emulateMedia({reducedMotion:'reduce'});
  await $('.note-item[data-id=n]').click();
  await $('[data-mode=split]').click();
  await resize(390,844);
  await expect($('[data-mode=split]')).toBeHidden();
  await expect($('#editorBody')).toHaveClass(/mode-edit/);
  await $('[data-mode=preview]').click();
  await expect($('#previewTitle')).toHaveText(title);
  assert.ok(await $('#previewTitle').evaluate(el=>el.clientHeight>50 && el.scrollWidth<=el.clientWidth));
  await $('#previewTitle').click();
  await expect($('#titleInput')).toBeFocused();
  await $('#titleInput').fill('保留这份标题');
  await $('#tagInput').focus();
  await expect($('#previewTitle')).toHaveText('保留这份标题');
  assert.ok(await $('.chip-x').evaluateAll(els=>els.length===2 && els.every(el=>el.offsetWidth>=36 && el.offsetHeight>=36)));
  await resize(1440,900);
  await expect($('#editorBody')).toHaveClass(/mode-split/);
  await expect($('#titleInput')).toHaveValue('保留这份标题');
  await p.evaluate(()=>{smartViews=[{id:'v',name:'散步',include:['杭州'],mode:'table'}];svOpen('v')});
  for(const width of [1440,781,780,769,768,390]) {
    await resize(width,640);
    await expect($('#svWorkspace')).toBeVisible();
    const layout = await p.evaluate(()=>{
      const rect = id=>document.getElementById(id).getBoundingClientRect();
      return [rect('svWorkspace').left,rect('paneNotebooks').right,rect('svWorkspace').right,innerWidth];
    });
    assert.equal(layout[0],width>768 ? layout[1] : 0);
    assert.equal(layout[2],layout[3]);
  }
  for(const pane of ['chat','mid','notebooks','editor']) {
    await p.evaluate(()=>svOpen('v'));
    await $(`#mobileNav [data-pane=${pane}]`).click();
    await expect($('#svWorkspace')).toBeHidden();
    await expect($('#mobileNav [aria-current=page]')).toHaveAttribute('data-pane',pane);
    const visible = {chat:'#paneChat',mid:'#paneNotes',notebooks:'#paneNotebooks',editor:'.pane-editor'}[pane];
    await expect($(visible)).toBeInViewport({ratio:.85});
    assert.equal(await $(visible).evaluate(el=>el.inert),false);
  }
  for(const [width,height] of [[390,844],[320,568],[780,480]]) {
    await resize(width,height);
    await p.evaluate(()=>openImportCenter());
    const choose = name=>$('#importFiles').setInputFiles({name,mimeType:'text/plain',buffer:Buffer.from('湖山手记')});
    count=6; await choose('笔记.md');
    await expect($('#btnImportApply')).toBeEnabled();
    await expect($('#importWarnings')).toBeInViewport({ratio:1});
    await expect($('#btnImportApply')).toBeInViewport({ratio:1});
    assert.ok(await p.evaluate(()=>{
      const rect=s=>document.querySelector(s).getBoundingClientRect();
      return rect('#importWarnings').top>=rect('.import-head').bottom && rect('#importWarnings').bottom<=rect('.import-actions').top;
    }),`预检提示被遮挡：${width}`);
    await choose('不支持.bin');
    await expect($('#btnImportApply')).toBeDisabled();
    await expect($('#importPreview')).toBeHidden();
    await expect($('#importError')).toBeInViewport();
    count=0; await choose('空文档.md');
    await expect($('#btnImportApply')).toHaveText('确认导入 0 篇');
    await expect($('#btnImportApply')).toBeDisabled();
    await $('#btnImportCancel').click();
  }
  assert.ok(!calls.some(c=>c.path==='/api/import/apply'));
  await resize(320,568);
  await p.evaluate(()=>cmdkOpen());
  await $('#btnCmdkClose').click();
  await expect($('#cmdkModal')).toBeHidden();
  unavailable=true;
  await p.evaluate(()=>openTrashModal());
  await expect($('#trashList .jj-state button')).toBeVisible();
  await expect($('#btnTrashEmpty')).toBeHidden();
  unavailable=false;await $('#trashList .jj-state button').click();
  await expect($('#trashList .jj-state button')).toHaveCount(0);
  await $('#btnTrashClose').click();
  await resize(1440,900);
  await p.evaluate(()=>{setFocusMode(true);cmdkOpen()});
  await expect($('#cmdkInput')).toBeFocused();
  await p.keyboard.press('Escape');
  await expect($('#cmdkModal')).toBeHidden();
  await expect($('#app')).toHaveClass(/focus-mode/);
  await p.keyboard.press('Escape');
  await expect($('#app')).not.toHaveClass(/focus-mode/);
  await $('#btnUserManage').click();
  await expect($('#selfLoginName')).toHaveText('登录名：林舟');
  await expect($('#btnSelfRename')).toBeVisible();
  await $('#btnSecurity').click();
  await $('#secNewPass').fill('示例一');await $('#secNewPass2').fill('示例二');
  await $('#btnSecChangePass').click();
  await expect($('#secNewPass2')).toHaveAttribute('aria-invalid','true');
  await expect($('#secError')).toContainText('不一致');
  await $('#secNewPass2').fill('示例一');
  await expect($('#secError')).toBeEmpty();
  await p.keyboard.press('Escape');await expect($('#btnSecurity')).toBeFocused();
  await p.keyboard.press('Escape');await expect($('#btnUserManage')).toBeFocused();
  await p.evaluate(()=>{currentUser.role='user';openAccountCenter()});
  await expect($('#selfLoginName')).toContainText('仅管理员可修改');
  await expect($('#btnSelfRename')).toBeHidden();
  await $('#btnUserClose').click();await resize(320,568);
  await p.evaluate(()=>{$('#authScreen').hidden=false;showAuthView('login');$('#authScreen').scrollTop=0});
  for (const id of ['btnShowRegister','btnShowForgot']) await expect($('#'+id)).toBeInViewport({ratio:1});
  assert.deepEqual(errors,[]);await context.close();
}
async function secondary(browser){
  const content='| 长列名 | 第二列 | 第三列 | 第四列 | 第五列 |\n|---|---|---|---|---|\n|甲|乙|丙|丁|戊|';
  const share=await openRealPage(browser,origin,()=>ok({...note,content}),{path:'/share.html?t=example',width:320,height:568});
  assert.ok(await share.page.locator('.body table').evaluate(el=>{
    el.scrollLeft=el.scrollWidth;
    return el.scrollLeft>0 && document.documentElement.scrollWidth===innerWidth;
  }));
  assert.deepEqual(share.errors,[]);await share.context.close();
  const admin=await openRealPage(browser,origin,()=>ok({user,users:[user],items:[]}),{path:'/admin.html',width:800,height:640});
  await admin.page.waitForSelector('#uRows tr');
  assert.ok(await admin.page.locator('.ac-grid:visible thead th').evaluateAll(els=>els.length>0 && els.every(el=>getComputedStyle(el).whiteSpace==='nowrap')));
  await admin.page.setViewportSize({width:320,height:568});
  const top=await admin.page.locator('.ac-top b').boundingBox();
  assert.ok(top.height<=27 && top.x+top.width<=320);
  assert.deepEqual(admin.errors,[]);await admin.context.close();
}
async function clipper(browser){
  const p=await browser.newPage({viewport:{width:380,height:540}});
  const errors=[];p.on('pageerror',e=>errors.push(e.message));
  await p.addInitScript(()=>{
    window.chrome={storage:{local:{get:async()=>({jj_server:'https://notes.example',jj_token:'sample'}),set:async()=>{}}},
      tabs:{query:async()=>[{id:1}]},scripting:{executeScript:async()=>[{result:{title:'湖山',text:'整页样本',selection:'选中样本',url:'https://example.test'}}]}};
  });
  await p.route('**/*',route=>{
    const file=new URL(route.request().url()).pathname.slice(1);
    if (['popup.html','popup.css','popup.js'].includes(file)) return route.fulfill({contentType:({'html':'text/html','css':'text/css','js':'text/javascript'})[file.split('.')[1]]+';charset=utf-8',body:src('clipper/'+file)});
    return route.fulfill({json:{items:[{id:'b',name:'随笔'}],ok:true}});
  });
  await p.goto('https://notes.example/popup.html');
  await expect(p.locator('#noteBody')).toHaveValue(/选中样本/);
  await p.click('[data-mode=page] svg');await expect(p.locator('#noteBody')).toHaveValue(/整页样本/);
  await p.emulateMedia({colorScheme:'dark'});await p.click('#btnSettings');await p.click('#btnBack');
  await p.click('#btnSave');await expect(p.locator('#viewDone')).toBeVisible();
  assert.deepEqual(errors,[]);await p.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  try {await workspace(browser);await secondary(browser);await clipper(browser);console.log('LAKE_NARROW_OK');}
  finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
