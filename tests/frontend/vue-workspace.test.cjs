'use strict';
// Use real entry points and disposable browser contexts, never the user's service or clipboard.
const assert = require('node:assert/strict');
const { chromium, expect } = require('@playwright/test');
const { fe, openRealPage, REAL_HOST } = require('./_fixture.cjs');
const origin = `https://${REAL_HOST}`;
const user = { id:'u', name:'林舟', role:'admin', status:'active' };
const notebooks = ['湖山手记','在读的书','设计观察','工作纪要','旅行清单','私人收藏'].map((name,i) => ({id:`b${i}`, name}));
const titles = ['沿着西湖，慢慢走','北山街的梧桐','山间茶室，雨后初晴','秋天的第一卷胶片','一张不赶时间的地图','湖边的旧书店','记一场日落'];
const notes = titles.map((title,i) => ({id:`n${i}`, notebookId:'b0', title, pinned:i===0,
  createdAt:Date.now()-86400000*i, updatedAt:Date.now()-3600000*(i+1),
  tags: i===0?['杭州','散步']:i%2?['随笔']:['旅行/江南'],
  content:i ? ['','沿街慢行，路边的梧桐叶落了一地。','停下来听檐下的雨声，喝一杯龙井。','整理旧相机时，发现一卷忘记冲洗的照片。','从杨公堤到茅家埠，留出一个空白的下午。','翻了一本写杭州山水的旧书。','太阳落到山背后，水面浮起细碎的光。'][i] :
    '## 早晨，从北山街出发\n\n七点的湖面很静。沿着北山街向西，穿过一排梧桐，第一班游船才刚刚离岸。\n\n![湖面](/lake.webp)\n\n## 在曲院风荷停一停\n\n绕过石桥，找一张面向湖心的长椅，坐到阳光落在水面上。\n\n> 给自己留一段没有安排的时间。',
}));
const ok = data => ({status:200, body:{ok:true,...data}});
const respond = path => {
  if (path==='/api/registration/requests') return ok({items:[{id:'r',name:'小溪',note:'整理工作笔记和读书摘录',ip:'192.168.1.8',createdAt:Date.now()}]});
  if (path==='/api/sessions') return ok({items:[{sid:'1',current:true,ua:'Edge · Windows',lastUsedAt:Date.now()}]});
  return ok({user, users:[user], notes, notebooks, items:[], mode:'approve', configured:true});
};
async function shot(page,name) {
  if (process.env.JIANJI_PREVIEWS !== '1') return;
  await page.waitForFunction(()=>!document.querySelector('#toast.show,#acToast.show'),null,{timeout:10000});
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({path:`design/round75-live-${name}.png`,animations:'disabled'});
}
async function test(browser) {
  assert.ok(!fe('admin.html').includes('jianji-ui/workspace.js'));
  assert.ok(fe('vendor/jianji-ui/workspace.js').includes('Permission is hereby granted'));
  for (const file of fe('index.html').matchAll(/<script src="((?:vendor\/jianji-ui\/|account-|chat-|note-)[^"?]+\.js)">/g)) {
    assert.ok(fe('sw.js').includes(`'/${file[1]}'`), `${file[1]} 没有预缓存`);
  }
  const {page,context,errors,calls} = await openRealPage(browser,origin,respond,{width:1440,height:940});
  page.setDefaultTimeout(4500);
  const $ = sel => page.locator(sel);
  await page.emulateMedia({reducedMotion:'reduce'});
  await $('.notebook-item[data-id=b0]').click();
  await $('.note-item[data-id=n0]').click();
  await $('[data-mode=preview]').click();
  await expect($('.preview-inner h2')).toHaveCount(2);
  await page.waitForFunction(()=>document.querySelector('.preview-inner img')?.naturalWidth>0);
  assert.deepEqual(await page.evaluate(()=>[1,23,24].map(h=>relativeTime(Date.now()-h*3600000))),['1 小时前','23 小时前','1 天前']);
  await expect($('.note-item.active .note-time')).toHaveText('1 小时前');
  await expect($('#titleInput')).toHaveAttribute('title',titles[0]);
  await shot(page,'reading');
  await $('#viewSwitch [data-view=timeline]').click();
  await expect($('.tl-item')).toHaveCount(notes.length);
  await shot(page,'timeline');
  const days=await page.evaluate(()=>state.notes.map(n=>({day:fmtDate(n.createdAt),count:1})));
  await page.route('**/api/stats/daily',route=>route.fulfill({json:{ok:true,days}}));
  await $('#viewSwitch [data-view=calendar]').click();
  await expect($('.cal .today .dot')).toBeVisible();
  await $('.cal .today').click();
  await expect($('.note-item')).toHaveCount(1);
  await shot(page,'calendar');
  await $('#viewSwitch [data-view=list]').click();
  await $('#btnUserManage').click();
  await expect($('#mySessionList')).toContainText('Edge · Windows');
  await expect($('#acSecurity')).toHaveAttribute('role','tabpanel');
  await shot(page,'settings');
  await $('[data-ac=security]').press('ArrowDown');
  await expect($('[data-ac=ai]')).toBeFocused();
  await expect($('#acAi')).not.toHaveAttribute('aria-busy','true');
  await $('#aiPersonalMode').selectOption('custom');
  await $('#aiPersonalModel').fill('draft');
  await $('[data-ac=data]').click(); await $('[data-ac=ai]').click();
  await expect($('#aiPersonalModel')).toBeVisible();
  assert.equal(calls.filter(c=>c.path==='/api/ai/personal').length,1);
  await expect($('#aiPersonalModel')).toHaveValue('draft');
  await $('[data-ac=security]').click();
  await $('#btnSelfDisplay').focus();
  await page.evaluate(()=>{window.answer=uiPrompt({title:'修改密码',twoPasswords:true});});
  const fields = $('.ui-dlg input');
  await shot(page,'dialog');
  await fields.first().fill('123');
  await fields.first().press('Enter');
  await expect($('.ui-dlg-err')).toContainText('至少 8 位');
  await fields.first().press('Shift+Tab');
  await expect($('.ui-dlg .primary')).toBeFocused();
  await page.keyboard.press('Escape');
  assert.equal(await page.evaluate(()=>window.answer),null);
  await expect($('#btnSelfDisplay')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect($('#userManageModal')).toBeHidden();
  await page.evaluate(()=>openChatSettings());
  await expect($('#acAi')).not.toHaveAttribute('aria-busy','true');
  await expect($('#aiPersonalModel')).toHaveValue('');
  assert.equal(calls.filter(c=>c.path==='/api/ai/personal').length,2);
  await page.keyboard.press('Escape');
  await page.evaluate(()=>{window.answer=uiPrompt({title:'选择笔记本',label:'名称',value:'记录',selectOptions:[{value:'a',label:'甲'},{value:'b',label:'乙'}],selectValue:'b'});});
  await $('.ui-dlg .primary').click();
  assert.deepEqual(await page.evaluate(()=>window.answer),['记录','b']);
  await page.evaluate(()=>{
    searchQuery='西湖'; searchHits=[{id:'n0',notebookId:'b0',title:'<i>西湖</i>',snippet:'<img src=x>西湖',tags:['<b>']}]; renderNotes();
  });
  await expect($('.note-item mark')).toHaveCount(2);
  await expect($('.note-item img,.note-item i,.note-tag b')).toHaveCount(0);
  await page.evaluate(()=>{ resetSearch();renderNotes(); });
  await $('#btnOutline').click();
  await expect($('#outlineList .o-item')).toHaveCount(2);
  await $('[data-ctx=ai]').click();
  await page.route('**/api/ai/chat', route=>route.fulfill({contentType:'text/event-stream',body:
    'data: {"type":"sources","notes":[{"id":"n0"}]}\n\ndata: {"type":"delta","text":"**北山街**出发，沿湖向西走到曲院风荷。清晨七点路上人少，适合慢慢散步。"}\n\n'}));
  await $('#chatInput').fill('上次记下的西湖散步路线，从哪里出发？');
  await $('#btnChatSend').click();
  await expect($('.msg-bubble strong')).toHaveText('北山街');
  await expect($('.source-title')).toHaveText(titles[0]);
  await expect($('.msg-acts button')).toHaveCount(3);
  await expect($('.msg-cursor')).toHaveCount(0);
  await shot(page,'assistant');
  await page.evaluate(()=>{
    window.originalStream=aiStream;
    aiStream=async(_,delta)=>{delta('已收到的片段'); await new Promise(resolve=>window.release=resolve);};
  });
  await $('#chatInput').fill('继续'); await $('#btnChatSend').click();
  await expect($('[data-live-reply]')).toContainText('已收到的片段');
  await $('#btnChatStop').click();
  await page.evaluate(()=>{window.release();aiStream=window.originalStream;});
  await expect($('.msg-cursor')).toHaveCount(0);
  await expect($('.chat-msg.assistant')).toHaveCount(2);
  await expect($('#chatInput')).toBeEnabled();
  // Even a late callback that ignores cancellation must not write to the new session.
  assert.deepEqual(await page.evaluate(async()=>{
    let late;
    aiStream=(_,delta)=>new Promise(resolve=>{late=()=>{delta('旧会话');resolve();};});
    document.querySelector('#chatInput').value='上一轮';
    const response=sendChatMessage();
    newConversation(); late(); await response; aiStream=window.originalStream;
    return [chatMessages.length, liveAnswer, chatBusy];
  }),[0,'',false]);
  await page.route('**/api/ai/agent', route=>route.fulfill({contentType:'text/event-stream',body:
    'data: {"type":"final","reply":"可以添加标签。","actions":[{"op":"tag","noteIds":["n0"],"add":["杭州"]}]}\n\n'}));
  await $('#btnAgentMode').click(); await $('#chatInput').fill('整理这篇笔记'); await $('#btnChatSend').click();
  await expect($('.agent-card')).toBeVisible();
  await $('.agent-act input').uncheck(); await expect($('.agent-f .primary')).toBeDisabled();
  await $('.agent-f button:not(.primary)').click(); await expect($('.agent-bubble')).toContainText('已忽略');
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(()=>{applyTheme('dark');showMobilePane('editor');});
  await expect($('.preview-inner')).toBeVisible();
  await shot(page,'dark390');
  await page.setViewportSize({width:320,height:720});
  await page.evaluate(()=>{uiConfirm({title:'清空当前对话？',message:'历史将不可找回。',danger:true});});
  assert.ok(await $('.ui-dlg').evaluate(el=>el.getBoundingClientRect().right<=innerWidth && el.scrollWidth<=el.clientWidth));
  await page.keyboard.press('Escape');
  assert.deepEqual(errors,[]); await context.close();
  const admin = await openRealPage(browser,origin,respond,{width:1280,path:'/admin.html'});
  await admin.page.click('[data-view=register]');
  await expect(admin.page.locator('#reqRows')).toContainText('小溪');
  await shot(admin.page,'register');
  assert.equal(await admin.page.evaluate(()=>fmtWhen(Date.now()-2*3600000)), '2 小时前');
  await admin.page.route('**/api/registration/requests',route=>route.fulfill({json:ok({items:[]}).body}));
  await admin.page.click('[data-a=approve]');
  await expect(admin.page.locator('#reqRows')).toContainText('暂无待审核的申请');
  await expect(admin.page.locator('#navRegBadge')).toBeHidden();
  assert.deepEqual(admin.errors,[]);await admin.context.close();
  const guest=await openRealPage(browser,origin,()=>({status:401,body:{detail:'未登录'}}),{width:1440,height:940});
  const auth=guest.page;
  await expect(auth.locator('#authName')).toBeVisible();
  await shot(auth,'login');
  await auth.click('#btnShowForgot'); await expect(auth.locator('#btnForgotBack')).toBeFocused();
  await auth.click('#btnForgotBack'); await expect(auth.locator('#authName')).toBeFocused();
  await auth.fill('#authName','test'); await auth.fill('#authPass','test');
  await auth.evaluate(()=>{
    window.submits=0;
    performLogin=()=>new Promise(resolve=>{window.submits++;window.done=resolve;});
    document.querySelector('#authPass').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true}));
  });
  assert.equal(await auth.evaluate(()=>window.submits),0);
  await auth.press('#authPass','Enter'); await auth.press('#authPass','Enter');
  await expect(auth.locator('#btnAuthLogin')).toHaveAttribute('aria-busy','true');
  await expect(auth.locator('#btnAuthRegister')).toBeDisabled();
  assert.equal(await auth.evaluate(()=>window.submits),1);
  await auth.evaluate(()=>window.done()); await expect(auth.locator('#btnAuthLogin')).toBeEnabled();
  assert.deepEqual(guest.errors,[]);await guest.context.close();
}
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  try {await test(browser);console.log('VUE_WORKSPACE_OK');} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
