'use strict';
const assert = require('node:assert/strict');
const { fe, buildPage, withPage } = require('./_fixture.cjs');

const html = fe('index.html');
const sw = fe('sw.js');
for (const [first, second] of [['style.css', 'workflow.css'], ['workspace-layout.js', 'events-panels.js'],
  ['events-workflow.js', 'events-selection.js'], ['capture-feedback.js', 'events-capture.js']]) {
  assert.ok(html.indexOf(`"${first}"`) > 0 && html.indexOf(`"${first}"`) < html.indexOf(`"${second}"`));
  for (const name of [first, second]) assert.ok(sw.includes(`'/${name}'`), `${name} 必须预缓存`);
}

const fixture = buildPage({
  bare: true,
  load: ['shared.js', 'core.js', 'store.js', 'wikilinks.js', 'note-preview.js', 'note-navigation.js', 'note-calendar.js', 'note-actions.js', 'note-trash.js', 'render.js', 'account-profile.js', 'account-integrations.js', 'users.js', 'panel-tabs.js',
    'events-editor.js', 'workspace-layout.js', 'events-panels.js', 'events-workflow.js', 'events-selection.js',
    'events-list.js', 'events-status.js'],
  init: `
    function loadSession(){return null}
    function apiFetch(){return Promise.resolve({items:[]})}
    function bindBusyClick(){} function openGraph(){} function edOverlayCloseAll(){}
    function aiExcludedMark(){return ''} function selAiExcludeLabel(){return '不参与 AI'}
    function katexEnhance(){} function mermaidEnhance(){}
    const opened=[]; function recordRecentNote(id){opened.push(id)}
    let selected, exported;
    function downloadBlob(blob,name){exported={blob,name}}
    const JJEd={attach(){},has:()=>true,focus(){},lineBounds:i=>({start:i,end:i+1}),
      scroller:()=>null,setSel:i=>{selected=i}};
  `,
  extra: `
    state={notebooks:[{id:'book',name:'随笔'}],notes:['a','b','c'].map((id,i)=>({
      id, title:'笔记'+id, notebookId:'book', pinned:!i, updatedAt:i+1, createdAt:Date.now(), tags:['散步'],
      content:'前言\\n\\n'.repeat(40)+'## 湖边的书店\\n\\n'+'正文\\n\\n'.repeat(40)
    }))};
    currentNotebookId='book'; currentNoteId='a'; viewMode='preview';
    document.addEventListener('DOMContentLoaded',()=>{
      initPanelBindings(); initEditorBindings(); bindNoteWorkflow(); renderNotes(); renderEditor();
    });
  `,
});

withPage(fixture, 'workspace-workflow', async page => {
  page.setDefaultTimeout(4000);
  const click = sel => page.locator(sel).first().click();
  assert.equal(await page.locator('.note-row').count(), 3);
  assert.equal(await page.locator('button#saveBadge').innerText(), '已同步');
  await click('#btnSelectNotes');
  await click('.note-item');
  assert.equal(await page.locator('.selbar').count(), 1);
  assert.equal(await page.locator('.note-item[aria-pressed=true]').count(), 1);
  await page.evaluate(() => { const n=noteById('b'); n.updatedAt=10; refreshNoteRow(n); });
  assert.deepEqual(await page.evaluate(()=>visibleNoteRows().map(r=>r.dataset.id)), ['a','b','c']);
  assert.equal(await page.locator('#noteList > .selbar:first-child').count(), 1);
  await click('[data-a=cancel]');
  await page.evaluate(()=>{midView='timeline';renderNotes()});
  await click('.tl-item');
  assert.equal(await page.evaluate(()=>opened.length), 1);
  await page.evaluate(()=>{searchQuery='湖边';searchHits=[{...noteById('b'),snippet:'湖边'}];renderNotes()});
  await click('.note-item');
  assert.deepEqual(await page.evaluate(()=>[opened.length,currentNoteId,searchHLQuery]), [2,'b','湖边']);
  assert.equal(await page.locator('#pvJump').isVisible(),true);
  await page.evaluate(()=>{clearSearchHL();searchQuery='';searchHits=null;midView='list';renderNotes()});
  await click('#btnOutline');
  await click('.o-item');
  assert.deepEqual(await page.evaluate(()=>[viewMode,$('.preview').scrollTop>0,$('#paneChat').offsetWidth]), ['preview',true,246]);
  await click('[data-mode=split]');
  await page.waitForFunction(()=>selected===80);
  await click('#btnEditorMore');
  await click('#btnFocus');
  assert.equal(await page.locator('#paneChat').isVisible(),false);
  await click('#btnExitFocus');
  assert.equal(await page.locator('#btnOutline').getAttribute('aria-expanded'),'true');
  await click('#btnChatClose');
  await page.setViewportSize({width:390,height:844});
  await click('#btnOutline');
  await click('.o-item');
  assert.equal(await page.evaluate(()=>mobilePane()),'editor');
  assert.deepEqual(await page.evaluate(async()=>{exportMarkdownNote({title:'草稿/一',content:'未保存内容'});return [exported.name,await exported.blob.text()]}),['草稿_一.md','未保存内容']);
}).then(()=>console.log('WORKSPACE_WORKFLOW_OK')).catch(e=>{console.error(e);process.exitCode=1});
