'use strict';
const assert = require('node:assert/strict');
const { fe, buildPage, withPage } = require('./_fixture.cjs');

async function main() {
  assert.ok(fe('sw.js').includes("'/wikilinks.js'"));
  const html = buildPage({
    load: ['shared.js', 'wikilinks.js', 'panel-tabs.js', 'events-panels.js', 'events-editor.js'],
    init: `
      let state = {notes:[
        {id:'src',title:'来源',content:'[[部署手册#备份|看备份]] [[缺页#章节|创建]]'},
        {id:'old',title:'部署手册',updatedAt:1,content:'旧版'},
        {id:'new',title:'部署手册',updatedAt:2,content:'前言\\n\\n'.repeat(50)+'###### 备份\\n[[#备份]]\\n\\n'+'正文\\n\\n'.repeat(50)}
      ]};
      let currentNoteId='src', saved=0, prompts=[], messages=[], selected, previewTimer;
      function currentNotebook(){ return {id:'book'}; }
      function currentNote(){ return state.notes.find(n => n.id === currentNoteId); }
      function openNote(id){ currentNoteId=id; renderEditor(); }
      function renderEditor(){
        const body = $('#editorBody');
        body.innerHTML='<div class="preview" style="height:250px;flex:none;width:400px"><div class="preview-inner"></div></div>';
        $('.preview-inner').innerHTML=renderMarkdown(currentNote().content);
        markMissingWikiLinks(currentNote());
      }
      function uid(){return 'created'} function markNote(){} function save(){saved++} function renderAll(){renderEditor()}
      function syncPause(){} function toast(m){messages.push(m)} function relativeTime(){return '刚刚'}
      function bindBusyClick(){} function openGraph(){} function mermaidEnhance(){} function katexEnhance(){}
      async function uiConfirm(o){ prompts.push(o.title); return true; }
      const JJEd={has:()=>true,lineBounds:i=>({start:i,end:i+1}),focus(){},setSel:i=>{selected=i},metrics:()=>null,scroller:()=>null};
    `,
    extra: `initPanelBindings(); bindWikilinkPreview(); $('#editorBody').className='editor-body mode-preview'; renderEditor();`,
  });
  await withPage(html, 'wiki-navigation', async page => {
    page.setDefaultTimeout(4000);
    const link = page.locator('.preview-inner .wikilink').first();
    assert.equal(await link.innerText(), '看备份');
    assert.deepEqual(await page.locator('.wikilink.missing').allTextContents(), ['创建']);
    await link.hover();
    await page.locator('.wl-card').waitFor({ state:'visible' });
    assert.equal(await page.locator('.wl-card .t').innerText(), '部署手册');
    assert.match(await page.locator('.wl-card .s').innerText(), /前言/);
    await link.click();
    assert.deepEqual(await page.evaluate(() => [currentNoteId,prompts.length,$('#editorBody').className]), ['new',0,'editor-body mode-preview']);
    assert.ok(await page.evaluate(() => $('.preview').scrollTop > 0 && Math.abs($('h6').getBoundingClientRect().top - $('.preview').getBoundingClientRect().top - 12) < 3));
    await page.evaluate(() => { $('#editorBody').className='editor-body mode-split'; });
    await link.click();
    assert.equal(await page.evaluate(() => selected), 100);
    await page.evaluate(() => openOrCreateWikiLink('部署手册#缺失章节'));
    assert.match(await page.evaluate(() => messages.at(-1)), /没有找到章节「缺失章节」/);
    await page.evaluate(() => { openNote('src'); schedulePreviewRender(); });
    await page.waitForFunction(() => !document.querySelector('.wl-card:not([hidden])'));
    await page.locator('.wikilink.missing').click();
    assert.deepEqual(await page.evaluate(() => [prompts,currentNote().title,saved]), [['创建笔记「缺页」？'],'缺页',1]);
    assert.deepEqual(await page.evaluate(() => {
      const box=document.createElement('div');
      box.innerHTML=renderMarkdown(`[[O'Brien#A & B|别名]] [[跨\n行]]`);
      return [box.querySelectorAll('.wikilink').length,box.querySelector('span').dataset.wtitle,box.querySelector('span').dataset.wanchor,
        wikiHeadingLine('```md\n## 备份\n```\n## 总览\n\n## 备份',encodeURIComponent('备份')),
        wikiHeadingLine('### Part One ###','part-one'),wikiHeadingLine('### C#','C#')];
    }),[1,"O'Brien",'A & B',5,0,0]);
  });
  console.log('WIKILINK_NAVIGATION_OK');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
