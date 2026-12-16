'use strict';
const assert = require('node:assert/strict');
const { buildPage, withPage, until } = require('./_fixture.cjs');

const html = buildPage({
  bare: true,
  load: ['shared.js','core.js','store.js','draft-recovery.js','note-sync.js','note-uploads.js',
    'ai-agent.js','agent-stream.js','insights.js','capture-feedback.js','events-capture.js',
    'events-selection.js','events-status.js'],
  init: `
    const API_BASE='', requests=[], uploads=[], batches=[];
    function loadSession(){return null}
    function userStorageKey(k){return 'test.'+k}
    function renderNotes(){} function renderAll(){} function renderNotebooks(){}
    function renderTags(){} function renderQuickCapture(){}
    function exportMarkdownNote(n){window.exported=n.content}
    function openListNote(id){currentNoteId=id}
    function apiFetch(path, opts) {
      requests.push({path,body:opts?.body});
      if(path.endsWith('/sync')) return new Promise((resolve,reject)=>batches.push({resolve,reject}));
      if(path.endsWith('/apply')) return Promise.resolve({applied:1,batchId:'b'});
      if(path.endsWith('/revert')) return Promise.resolve({reverted:0,skipped:1,conflicts:[{reason:'changed'}]});
      if(path.endsWith('/share')) return Promise.resolve({shared:false});
      return Promise.resolve(structuredClone(state));
    }
    window.fetch = () => new Promise((resolve,reject)=>uploads.push({reject,done:url=>resolve({ok:true,json:async()=>({ok:true,url})})}));
    const JJEd={has:()=>true,getText:()=>currentNote().content,getSel:()=>({start:0,end:0}),
      insertText(t){currentNote().content+=t;markNote(currentNoteId)},
      replaceRange(a,b,t){const n=currentNote();n.content=n.content.slice(0,a)+t+n.content.slice(b);markNote(n.id)}};
  `,
  extra: `
    currentUser={id:'u'}; currentNotebookId='book'; currentNoteId='a';
    state={notebooks:[{id:'book',name:'随笔'}],notes:['a','b'].map(id=>({id,content:id,title:id,notebookId:'book',tags:[],updatedAt:1}))};
    localStorage.clear(); resetSyncSession(); initCaptureBindings();
    const file={name:'同名.png',size:20,type:'image/png'};
    document.documentElement.dataset.theme='dark';
  `,
});

withPage(html,'audit-write',async page=>{
  page.setDefaultTimeout(4000);
  const run=fn=>page.evaluate(fn);
  const wait=fn=>until(page,fn,null,'等待页面回执');
  const input=page.locator('#qcText');
  await input.fill('本机草稿');
  await page.locator('#qcSend').click();
  assert.match(await page.locator('#qcResultText').textContent(),/本机已保存.*正在同步/);
  await input.fill('下一条');
  await run(()=>batches.shift().reject(Error('断网')));
  await wait(()=>$('#qcResultText').textContent.includes('同步失败'));
  assert.equal(await input.inputValue(),'下一条');
  await page.locator('#qcRetry').click();
  await run(()=>batches.shift().resolve({applied:{}}));
  await wait(()=>$('#qcResultText').textContent.includes('已同步'));
  await run(()=>{ window.setOriginal=Storage.prototype.setItem;Storage.prototype.setItem=()=>{throw Error('磁盘已满')}; });
  await page.locator('#qcSend').click();
  await run(()=>batches.shift().reject(Error('断网')));
  await wait(()=>$('#qcResultText').textContent.includes('本机保存失败'));
  assert.equal(await input.inputValue(),'下一条');
  await page.locator('#qcExport').click();
  assert.equal(await run(()=>window.exported),'下一条');
  await run(()=>{Storage.prototype.setItem=window.setOriginal;});
  await page.locator('#qcRetry').click();
  await run(()=>batches.shift().resolve({applied:{}}));
  await wait(()=>saveStatus==='saved');
  assert.equal(await run(()=>state.notes.length),4);
  await run(()=>{handleDroppedFiles([file,file]);currentNoteId='b';uploads[1].done('/two');uploads[0].done('/one')});
  await wait(()=>noteById('a').content.includes('/one'));
  assert.deepEqual(await run(()=>[noteById('a').content,currentNote().content]),['a![](/one)\n![](/two)\n','b']);
  await run(()=>batches.shift().resolve({applied:{}}));
  await wait(()=>batches.length===1);
  await run(()=>batches.shift().resolve({applied:{}}));
  await run(()=>{handleDroppedFiles([file]);currentNote().content='手动移除';uploads[2].done('/cancelled')});
  await wait(()=>$('#toast').textContent.includes('未插入'));
  assert.equal(await run(()=>currentNote().content),'手动移除');
  await run(()=>{handleDroppedFiles([file]);currentNoteId='a';uploads[3].reject(Error('断网'))});
  await wait(()=>$('#toast').textContent.includes('上传失败'));
  assert.equal(await run(()=>noteById('b').content.trim()),'手动移除');
  await run(()=>batches.shift().resolve({applied:{}}));
  await wait(()=>saveStatus==='saved');
  await run(()=>copyNoteShareLink('b'));
  assert.equal(await page.locator('#btnShareCreate').isVisible(),true);
  assert.equal(await run(()=>requests.filter(r=>r.path.endsWith('/share') && r.body).length),0);
  await run(()=>{
    $('#shareModal').hidden=true;
    const actions=[{op:'tag',noteIds:['a'],add:['书']},{op:'trash',noteIds:['b']}];
    const host=document.createElement('div');host.id='testCard';document.body.append(host);
    _agentCard(host,'',actions,{a:{contentHash:'source',updatedAt:1},b:{updatedAt:2}});
    host.querySelectorAll('input')[1].click();host.querySelector('.primary').click();
  });
  await wait(()=>document.querySelector('#testCard .applied'));
  assert.deepEqual(await run(()=>requests.find(r=>r.path.endsWith('/apply')).body.expectedStates),{a:{contentHash:'source',updatedAt:1}});
  await run(()=>$('#testCard .agent-f button').click());
  await wait(()=>$('#testCard').textContent.includes('跳过 1 项'));
  assert.match(await page.locator('#testCard').textContent(),/保留后续修改/);
  await run(()=>renderReview({todayCount:21,totalNotes:21,totalChars:42,today:Array.from({length:20},(_,i)=>({id:String(i),title:'记录',createdAt:Date.now()}))}));
  assert.equal(await page.locator('#reviewBody .stat-card:last-child .n').textContent(),'21');
  assert.equal(await page.locator('#reviewBody .review-item').count(),20);
}).then(()=>console.log('WRITE_WORKFLOW_OK')).catch(e=>{console.error(e);process.exitCode=1});
