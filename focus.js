'use strict';
/* Fullscreen changes the layout, never the prompt or editor DOM. */
state.focusToolsOpen=false;
state.focusFindOpen=false;
uiViewKeys.push('focusToolsOpen','focusFindOpen');
let focusRestoring=false,focusLayoutToken=0,focusFindReturn=null;
const focusPresentation=applyPresentation,focusSyncScroll=syncPreviewScroll;
syncPreviewScroll=function(...args){if(!focusRestoring)return focusSyncScroll(...args)};

function focusWorkspace(){return state.page==='workspace'&&state.fullscreen&&!!current()}
function focusSnapshot(){
 const source=document.getElementById('source'),preview=document.getElementById('previewScroll');
 return{source,preview,top:source?.scrollTop,left:source?.scrollLeft,previewTop:preview?.scrollTop,
  selection:source?[source.selectionStart,source.selectionEnd,source.selectionDirection]:null,
  active:document.activeElement};
}
function focusChangeLayout(change,{focusSource=false,focusTarget=null}={}){
 const snapshot=focusSnapshot(),token=++focusLayoutToken;focusRestoring=true;
 change();applyPresentation();
 function restore(){
  if(token!==focusLayoutToken)return;
  const {source,preview}=snapshot;
  if(source?.isConnected){
   if(snapshot.selection)source.setSelectionRange(...snapshot.selection);
   if(focusTarget?.isConnected)focusTarget.focus({preventScroll:true});
   else if(focusSource&&state.view!=='preview')source.focus({preventScroll:true});
   else if(snapshot.active?.isConnected&&snapshot.active.getClientRects().length)snapshot.active.focus({preventScroll:true});
   source.scrollTop=snapshot.top;source.scrollLeft=snapshot.left;
  }
  if(preview?.isConnected)preview.scrollTop=snapshot.previewTop;
 }
 restore();requestAnimationFrame(()=>{restore();requestAnimationFrame(()=>{restore();if(token===focusLayoutToken)focusRestoring=false})});
 uiCapture();
}
function focusFullscreen(value){
 if(typeof finishPromptName==='function')finishPromptName({blur:true});
 focusChangeLayout(()=>{state.fullscreen=value;state.focusToolsOpen=false;state.focusFindOpen=false});
}
function focusFind(){
 if(state.page!=='workspace'||!current())return;
 focusFindReturn=focusSnapshot();
 const input=document.getElementById('moduleFind');
 if(state.fullscreen)focusChangeLayout(()=>{state.focusFindOpen=true},{focusTarget:input});
 input?.focus({preventScroll:true});input?.select();
}
function focusCloseFind(){
 const input=document.getElementById('moduleFind');
 focusChangeLayout(()=>{
  state.focusFindOpen=false;state.query='';state.matchIndex=-1;
  if(input)input.value='';updatePreview();
 },{focusSource:focusFindReturn?.active?.id==='source'||document.activeElement===input});
 focusFindReturn=null;
}
function focusDecorate(){
 const body=document.querySelector('.editorbody');if(state.page!=='workspace'||!current()||!body)return;
 let dock=body.querySelector('.focus-dock');
 if(!dock){
  dock=document.createElement('div');dock.className='focus-dock';dock.setAttribute('aria-label','专注模式工具');
  dock.innerHTML='<button class="focus-tool-toggle" data-action="focus-tools" aria-controls="focusManagedTools"></button><button data-action="focus-exit" title="退出全屏（Esc）">退出全屏</button>';
  body.prepend(dock);
 }
 const entrybar=body.querySelector('.entrybar');if(entrybar)entrybar.id='focusManagedTools';
 const toggle=dock.querySelector('.focus-tool-toggle');toggle.textContent=state.focusToolsOpen?'收起工具':'展开工具';toggle.setAttribute('aria-expanded',String(!!state.focusToolsOpen));
 const actions=body.querySelector('.entryactions');
 if(actions&&!actions.querySelector('[data-action="focus-find"]'))actions.insertAdjacentHTML('beforeend','<button class="small quiet focus-find-trigger" data-action="focus-find" title="查找正文（Ctrl+F）">查找</button>');
 const findbar=body.querySelector('.findbar');
 if(findbar&&!findbar.querySelector('.focus-find-close'))findbar.insertAdjacentHTML('beforeend','<button class="small quiet focus-find-close" data-action="focus-find-close" aria-label="关闭正文查找" title="关闭查找（Esc）">×</button>');
}
applyPresentation=()=>{
 focusPresentation();focusDecorate();
 const active=focusWorkspace();
 document.body.classList.toggle('focus-pure',active&&!state.focusToolsOpen);
 document.body.classList.toggle('focus-tools-open',active&&!!state.focusToolsOpen);
 document.body.classList.toggle('focus-find-open',active&&!!state.focusFindOpen);
};
window.addEventListener('click',ev=>{
 const button=ev.target.closest('[data-action]');if(!button)return;const action=button.dataset.action;
 if(!['focus-tools','focus-exit','focus-find','focus-find-close','fullscreen','view-mode'].includes(action))return;
 if(action==='view-mode'&&!focusWorkspace())return;
 ev.preventDefault();ev.stopImmediatePropagation();
 if(action==='fullscreen'||action==='focus-exit')focusFullscreen(action==='fullscreen'?!state.fullscreen:false);
 else if(action==='focus-tools')focusChangeLayout(()=>{state.focusToolsOpen=!state.focusToolsOpen});
 else if(action==='focus-find')focusFind();
 else if(action==='focus-find-close')focusCloseFind();
 else focusChangeLayout(()=>{state.view=button.dataset.mode});
},true);
window.addEventListener('keydown',ev=>{
 if(ev.isComposing||ev.keyCode===229){if(state.fullscreen&&['Escape','F11'].includes(ev.key))ev.stopImmediatePropagation();return}
 if(document.querySelector('#modalRoot .modal,.parts-overlay,.parts-pick')||ev.target.classList?.contains('prompt-name-input')||ev.target.classList?.contains('tag-edit-input')||ev.target.classList?.contains('section-name-input'))return;
 if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='f'&&state.page==='workspace'&&current()){
  ev.preventDefault();ev.stopImmediatePropagation();focusFind();return;
 }
 if(ev.key==='F11'&&['workspace','combo'].includes(state.page)){
  ev.preventDefault();ev.stopImmediatePropagation();focusFullscreen(!state.fullscreen);return;
 }
 if(ev.key==='Escape'&&focusWorkspace()){
  ev.preventDefault();ev.stopImmediatePropagation();
  if(state.focusFindOpen)focusCloseFind();else if(state.inspector&&state.focusToolsOpen){state.inspector='';renderInspector()}else focusFullscreen(false);
 }
},true);
applyPresentation();
