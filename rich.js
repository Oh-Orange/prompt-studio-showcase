'use strict';
/* Markdown parsing, immutable pictures and isolated Mermaid rendering. */
const richParser=window.markdownit({html:false,linkify:true,breaks:true,typographer:false});
let richQuery='',richSource='',richSerial=0,richHydrationFrame=0;
const richDiagramCache=new Map(),richPreviousDiagrams=new Map();
function richMarked(text){
 const fragments=String(text).split(/(\$\{[^{}\n]+\}|\{\{[^{}\n]+\}\})/g);
 return fragments.map(part=>{if(parseVars(part)[0]?.expression===part)return varInline(part);const escaped=E(part);if(!richQuery)return escaped;
  return escaped.replace(new RegExp(E(richQuery).replace(/[.*+?^${}()|[\]\\]/g,'\\$&'),'gi'),m=>'<mark>'+m+'</mark>')}).join('');
}
richParser.inline.ruler.before('escape','prompt_variable',(s,silent)=>{
 const match=/^(\$\{[^{}\n]+\}|\{\{[^{}\n]+\}\})/.exec(s.src.slice(s.pos));if(!match)return false;
 if(!silent){const token=s.push('prompt_variable','',0);token.content=match[0]}s.pos+=match[0].length;return true;
});
richParser.renderer.rules.prompt_variable=(tokens,i)=>varInline(tokens[i].content);
richParser.renderer.rules.text=(tokens,i)=>richMarked(tokens[i].content);
richParser.renderer.rules.code_inline=(tokens,i)=>'<code>'+varInline(tokens[i].content)+'</code>';
richParser.renderer.rules.s_open=()=>'<del>';
richParser.renderer.rules.s_close=()=>'</del>';
const richDefaultToken=richParser.renderer.renderToken.bind(richParser.renderer);
richParser.renderer.renderToken=(tokens,i,options)=>{
 const token=tokens[i];if(token.map&&token.nesting!==-1){token.attrSet('data-line',String(token.map[0]));token.attrSet('data-end-line',String(token.map[1]))}
 return richDefaultToken(tokens,i,options);
};
richParser.renderer.rules.list_item_open=(tokens,i,options)=>{
 const following=tokens[i+2];const first=following?.type==='inline'?following.children?.[0]:null;
 if(first?.type==='text'&&/^\[[ xX]\]\s/.test(first.content)){
  tokens[i].attrJoin('class','task-list-item');const checked=/^\[[xX]\]/.test(first.content);first.content=first.content.slice(4);
  const checkbox=new following.constructor('html_inline','',0);checkbox.content='<input type="checkbox" disabled tabindex="-1" '+(checked?'checked':'')+' aria-label="'+(checked?'已完成':'未完成')+'">';following.children.unshift(checkbox);
 }
 return richParser.renderer.renderToken(tokens,i,options);
};
const richImageKey=url=>/^assets\/(ps-[a-f0-9]{64}\.(?:png|jpg|webp|gif))$/.exec(url)?.[1];
richParser.renderer.rules.image=(tokens,i)=>{
 const t=tokens[i],url=t.attrGet('src')||'',key=richImageKey(url),alt=t.content||'图片';
 let src=key?db.assets[key]:/^data:image\/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/.test(url)?url:'';
 if(!src)return '<span class="rich-image-missing" role="status">'+E(alt)+' · '+(key?'图片资源缺失':/^https?:\/\//i.test(url)?'网络图片未收进本地，请下载后插入':'图片未找到，请重新插入')+'</span>';
 return '<img class="rich-image" src="'+E(src)+'" alt="'+E(alt)+'" title="点击放大查看" tabindex="0" loading="lazy">';
};
richParser.renderer.rules.fence=(tokens,i)=>{
 const t=tokens[i],lang=t.info.trim().split(/\s/)[0].toLowerCase(),line=t.map?.[0]||0,end=t.map?.[1]||line+1;
 if(lang==='mermaid'){
  const marker=richSource.split('\n')[line]?.trim().match(/^(`{3,}|~{3,})/)?.[1]||'```';
  const last=richSource.split('\n')[end-1]?.trim()||'';
  const closed=last[0]===marker[0]&&last.length>=marker.length&&new RegExp('^'+marker[0]+'{'+marker.length+',}\\s*$').test(last);
  return '<figure class="rich-diagram" data-line="'+line+'" data-end-line="'+end+'" data-closed="'+closed+'"><div class="rich-diagram-display" aria-live="polite">'+(closed?'正在生成图表…':'补全代码块后显示图表')+'</div><div class="rich-diagram-tools"><button data-rich="enlarge">放大</button><button data-rich="png">PNG</button><button data-rich="svg">SVG</button><button data-rich="source">源码</button></div><details class="rich-diagram-source"><summary>图表源码</summary><pre><code>'+E(t.content)+'</code></pre></details></figure>';
 }
 let content=varInline(t.content);if(lang&&window.hljs?.getLanguage(lang)&&!parseVars(t.content).length&&t.content.length<100000){try{content=window.hljs.highlight(t.content,{language:lang,ignoreIllegals:true}).value}catch{}}
 return '<pre data-line="'+line+'" data-end-line="'+end+'"><code class="'+(lang?'language-'+E(lang):'')+'">'+content+'</code></pre>';
};
md=(text,query='')=>{
 richQuery=query;richSource=String(text||'');
 try{return richParser.render(richSource)||'<p class="muted">在左侧输入内容，这里会实时显示 Markdown 效果。</p>'}
 catch{return '<pre>'+E(richSource)+'</pre><p class="rich-render-error">预览暂时无法排版，原文已保留。</p>'}
 finally{richQuery=''}
};

/* Mermaid executes inside its own sandboxed frame, with a native UI deadline. */
let richWorker=null,richWorkerReady=null,richWorkerSource=null,richWorkerQueue=Promise.resolve(),richWorkerJob=null;
const richDiagramSource=figure=>figure.querySelector('.rich-diagram-source code')?.textContent||'';
window.addEventListener('message',ev=>{
 if(!richWorker||ev.source!==richWorker.contentWindow||ev.data?.channel!=='prompt-studio-mermaid')return;
 if(ev.data.type==='ready'){richWorkerReady?.resolve();return}
 if(richWorkerJob&&ev.data.id===richWorkerJob.id){const job=richWorkerJob;richWorkerJob=null;ev.data.ok?job.resolve(ev.data.svg):job.reject(Error(ev.data.error||'图表语法无法识别'))}
});
async function richCreateWorker(){
 if(richWorker)return richWorkerReady.promise;
 if(!richWorkerSource)richWorkerSource=window.loadPreviewResource('mermaid.min.js');
 const source=await richWorkerSource;
 if(richWorker)return richWorkerReady.promise;
 let resolve;const promise=new Promise(r=>{resolve=r});richWorkerReady={promise,resolve};
 const frame=document.createElement('iframe');frame.className='rich-worker';frame.setAttribute('sandbox','allow-scripts');frame.setAttribute('aria-hidden','true');frame.tabIndex=-1;
 const runner="mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'neutral',fontFamily:'Microsoft YaHei, Arial, sans-serif',maxTextSize:50000,maxEdges:1000,flowchart:{htmlLabels:false,useMaxWidth:false},sequence:{useMaxWidth:false}});window.addEventListener('message',async e=>{if(e.data?.type!=='render')return;try{const r=await mermaid.render(e.data.id,e.data.text);parent.postMessage({channel:'prompt-studio-mermaid',id:e.data.id,ok:true,svg:r.svg},'*')}catch(error){parent.postMessage({channel:'prompt-studio-mermaid',id:e.data.id,ok:false,error:String(error.message||error).slice(0,550)},'*')}document.querySelectorAll('body > div').forEach(n=>n.remove())});parent.postMessage({channel:'prompt-studio-mermaid',type:'ready'},'*');";
 frame.srcdoc='<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; script-src &#39;unsafe-inline&#39;; style-src &#39;unsafe-inline&#39;; img-src data:;"></head><body><script>'+source.replace(/<\/script/gi,'<\\/script')+'<\/script><script>'+runner+'<\/script></body></html>';
 richWorker=frame;document.body.append(frame);return promise;
}
function richResetWorker(){richWorker?.remove();richWorker=null;richWorkerReady=null;richWorkerJob=null}
function richRenderDiagram(text){
 if(richDiagramCache.has(text))return Promise.resolve(richDiagramCache.get(text));
 const request=richWorkerQueue.catch(()=>{}).then(async()=>{
  if(richDiagramCache.has(text))return richDiagramCache.get(text);
  if(text.length>50000)throw Error('图表超过 50000 字符，请拆分为较小的图表');
  let timeout;try{
   const work=(async()=>{await richCreateWorker();return new Promise((resolve,reject)=>{const id='psDiagram'+(++richSerial);richWorkerJob={id,resolve,reject};richWorker.contentWindow.postMessage({type:'render',id,text},'*')})})();
   const svg=await Promise.race([work,new Promise((_,reject)=>{timeout=setTimeout(()=>{richResetWorker();reject(Error('图表生成超时，请减少节点后重试'))},12000)})]);
   const sanitized=richCleanSVG(svg);richDiagramCache.set(text,sanitized);if(richDiagramCache.size>80)richDiagramCache.delete(richDiagramCache.keys().next().value);return sanitized;
  }finally{clearTimeout(timeout)}
 });richWorkerQueue=request;return request;
}
function richCleanSVG(value){
 const documentSVG=new DOMParser().parseFromString(value,'image/svg+xml');
 if(documentSVG.querySelector('parsererror')||documentSVG.documentElement.localName!=='svg')throw Error('图表结果无法显示');
 documentSVG.querySelectorAll('script,foreignObject,iframe,image').forEach(n=>n.remove());
 for(const element of documentSVG.querySelectorAll('*'))for(const attr of [...element.attributes])if(/^on/i.test(attr.name)||(/href$/i.test(attr.name)&&!attr.value.startsWith('#')))element.removeAttribute(attr.name);
 const svg=documentSVG.documentElement;svg.setAttribute('xmlns','http://www.w3.org/2000/svg');svg.setAttribute('role','img');svg.setAttribute('aria-label','提示词流程图');
 return new XMLSerializer().serializeToString(svg);
}
function richHydrate(root=document){
 for(const figure of root.querySelectorAll('.rich-diagram:not([data-render-state])')){
  figure.dataset.renderState='pending';const text=richDiagramSource(figure),display=figure.querySelector('.rich-diagram-display');
  const old=richPreviousDiagrams.get(figure.dataset.line);if(old)display.innerHTML=old+'<span class="rich-updating">正在更新图表</span>';
  if(figure.dataset.closed==='false'){figure.dataset.renderState='incomplete';continue}
  const run=()=>{if(!figure.isConnected)return;richRenderDiagram(text).then(svg=>{
   if(!figure.isConnected||richDiagramSource(figure)!==text)return;
   figure.dataset.renderState='ready';display.innerHTML=svg;figure._richSvg=svg;richPreviousDiagrams.set(figure.dataset.line,svg);
  }).catch(error=>{
   if(!figure.isConnected)return;figure.dataset.renderState='error';
   if(!old)display.replaceChildren();const notice=document.createElement('div');notice.className='rich-render-error';notice.textContent='第 '+(Number(figure.dataset.line)+1)+' 行图表未更新：'+error.message;display.append(notice);figure.querySelector('details').open=true;
  })};
  if(richDiagramCache.has(text))run();else setTimeout(run,260);
 }
}
function richScheduleHydration(){if(richHydrationFrame)return;richHydrationFrame=setTimeout(()=>{richHydrationFrame=0;richHydrate()},20)}
new MutationObserver(richScheduleHydration).observe(document.getElementById('content'),{childList:true,subtree:true});
new MutationObserver(richScheduleHydration).observe(document.getElementById('modalRoot'),{childList:true,subtree:true});
const richPreviousUpdate=updatePreview;
let richPreviewScope='';
updatePreview=()=>{
 const scope=[state.owner,state.project,state.entry,state.section,state.historyVersion].join('|');
 const sameScope=scope===richPreviewScope;if(!sameScope){richPreviousDiagrams.clear();richPreviewScope=scope}
 const preview=document.getElementById('previewScroll'),top=preview?.scrollTop||0;
 if(sameScope)for(const figure of document.querySelectorAll('#preview .rich-diagram'))if(figure._richSvg)richPreviousDiagrams.set(figure.dataset.line,figure._richSvg);
 richPreviousUpdate();if(preview)preview.scrollTop=top;richScheduleHydration();
};

/* Measure wrapped source lines so a short code fence aligns with a tall graph. */
let richLineMap=null;
function richSourceLineOffsets(source){
 const style=getComputedStyle(source),signature=[source.value,source.clientWidth,style.fontSize,style.lineHeight,style.fontFamily].join('|');
 if(richLineMap?.signature===signature)return richLineMap.offsets;
 const mirror=document.createElement('div');mirror.className='rich-source-measure';
 for(const property of ['fontFamily','fontSize','fontWeight','lineHeight','letterSpacing','tabSize','paddingLeft','paddingRight','paddingTop','paddingBottom','wordBreak','overflowWrap','whiteSpace'])mirror.style[property]=style[property];
 mirror.style.width=source.clientWidth+'px';mirror.style.boxSizing='border-box';mirror.style.whiteSpace='pre-wrap';
 const lines=source.value.split('\n');for(let i=0;i<lines.length;i++){const row=document.createElement('div');row.textContent=lines[i]||'\u200b';mirror.append(row)}
 document.body.append(mirror);const bounds=mirror.getBoundingClientRect(),offsets=[...mirror.children].map(n=>n.getBoundingClientRect().top-bounds.top);offsets.push(mirror.scrollHeight);mirror.remove();richLineMap={signature,offsets};return offsets;
}
function richTargetForSource(source,preview){
 const nodes=[...preview.querySelectorAll('[data-line]')].filter(n=>n.getClientRects().length);
 if(!nodes.length)return 0;const offsets=richSourceLineOffsets(source),y=source.scrollTop;
 let line=0;while(line+1<offsets.length&&offsets[line+1]<=y)line++;
 const fraction=(y-offsets[line])/Math.max(1,(offsets[line+1]||offsets[line]+24)-offsets[line]),position=line+fraction;
 let before=nodes[0],after=null;for(const node of nodes){if(Number(node.dataset.line)<=position&&Number(node.dataset.line)>=Number(before.dataset.line))before=node;else if(Number(node.dataset.line)>position&&(!after||Number(node.dataset.line)<Number(after.dataset.line)))after=node}
 const bounds=preview.getBoundingClientRect(),top=n=>n.getBoundingClientRect().top-bounds.top+preview.scrollTop;
 const start=Number(before.dataset.line),end=after?Number(after.dataset.line):Math.max(start+1,Number(before.dataset.endLine)||offsets.length-1);
 return top(before)+Math.max(0,Math.min(1,(position-start)/Math.max(1,end-start)))*((after?top(after):preview.scrollHeight)-top(before));
}
syncPreviewScroll=()=>{
 if(focusRestoring||state.page!=='workspace'||state.view!=='split')return;
 const source=document.getElementById('source'),preview=document.getElementById('previewScroll');if(!source||!preview)return;
 const maximum=source.scrollHeight-source.clientHeight;if(maximum<=0)return;
 preview.scrollTop=source.scrollTop>=maximum-2?preview.scrollHeight-preview.clientHeight:richTargetForSource(source,preview);
};

/* Picture insertion captures the original editor and selection before async IO. */
const richPreviousImport=importModal;
uiDialogKeys.push('pendingPromptImages');
importModal=()=>{state.pendingPromptImages={};richPreviousImport()};
const richIndependentImport=importIndependentDraft;
importIndependentDraft=()=>{
 const name=document.getElementById('importName')?.value.trim(),text=document.getElementById('importBody')?.value;
 if(name&&text?.trim()){Object.assign(db.assets,state.pendingPromptImages||{});state.pendingPromptImages={}}
 richIndependentImport();
};
const richPreviousDecorate=decorateDesktop;
decorateDesktop=()=>{
 richPreviousDecorate();const actions=document.querySelector('.entryactions');
 if(actions&&!state.historyVersion&&!actions.querySelector('[data-action="rich-insert-image"]'))actions.insertAdjacentHTML('beforeend','<button class="small quiet" data-action="rich-insert-image" title="插入正文图片，也可粘贴或拖入">插入图片</button>');
 const box=document.querySelector('.settingsbox');if(box){for(const metric of box.querySelectorAll('.metric'))if(metric.textContent.endsWith('产品图片'))metric.lastChild.textContent='图片资源'}
 richScheduleHydration();
};
function richInsertionContext(source=document.getElementById('source')){return source&&!source.readOnly?{source,start:source.selectionStart,end:source.selectionEnd,entry:current(),section:state.section,body:source.value}:null}
async function richInsertAsset(context,result,name='图片'){
 if(!result.ok)throw Error(result.error);if(result.cancelled)return;
 if(!context||context.entry!==current()||!context.source.isConnected||context.section!==state.section||context.source.value!==context.body)throw Error('编辑位置已改变，请回到原提示词重新插入图片');
 const nameSafe=name.replace(/[\[\]\\\r\n]/g,' ').trim()||'图片';db.assets[result.key]=result.data;
 const prefix=context.start&&context.body[context.start-1]!=='\n'?'\n':'';
 const value=prefix+'!['+nameSafe+']('+result.reference+')\n';
 context.source.focus({preventScroll:true});context.source.setSelectionRange(context.start,context.end);
 const inserted=document.execCommand('insertText',false,value);if(!inserted)context.source.setRangeText(value,context.start,context.end,'end');
 if(context.entry[context.section]!==context.source.value)context.source.dispatchEvent(new Event('input',{bubbles:true}));
 persist();
}
const richReadFile=file=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(Error('图片读取失败'));reader.readAsDataURL(file)});
async function richInsertFiles(files,context){
 for(const file of files){if(file.size>16*1024*1024)throw Error('图片超过 16 MB，请缩小后再插入');const value=await richReadFile(file),result=await window.pywebview.api.prepare_image(value);await richInsertAsset(context,result,file.name.replace(/\.[^.]+$/,''));context=richInsertionContext(context.source)}
}
window.addEventListener('paste',ev=>{
 if(ev.target.id!=='source'||ev.target.readOnly)return;const files=[...ev.clipboardData.items].filter(x=>x.kind==='file'&&x.type.startsWith('image/')).map(x=>x.getAsFile()).filter(Boolean);if(!files.length)return;
 ev.preventDefault();ev.stopImmediatePropagation();richInsertFiles(files,richInsertionContext(ev.target)).catch(e=>toast(e.message));
},true);
window.addEventListener('dragover',ev=>{if(ev.target.id==='source'&&[...ev.dataTransfer.items].some(x=>x.kind==='file')){ev.preventDefault();ev.dataTransfer.dropEffect=ev.target.readOnly?'none':'copy'}},true);
window.addEventListener('drop',ev=>{
 if(ev.target.id!=='source'||![...ev.dataTransfer.files].length)return;ev.preventDefault();ev.stopImmediatePropagation();if(ev.target.readOnly)return;
 const files=[...ev.dataTransfer.files];if(files.some(x=>!/^image\/(png|jpeg|webp|gif)$/.test(x.type))){toast('正文拖入目前支持 PNG、JPG、WebP、GIF 图片');return}
 richInsertFiles(files,richInsertionContext(ev.target)).catch(e=>toast(e.message));
},true);

/* A temporary viewer keeps long text free of persistent diagram controls. */
let richViewer=null;
function richOpenViewer(element){
 if(richViewer)richCloseViewer();const figure=element.closest('.rich-diagram'),svg=figure?figure._richSvg:null;
 if(figure&&!svg){toast('图表生成完成后可以放大查看');return}
 const before=document.activeElement,overlay=document.createElement('div');overlay.className='rich-viewer';overlay.setAttribute('role','dialog');overlay.setAttribute('aria-modal','true');overlay.setAttribute('aria-label',figure?'图表查看':'图片查看');
 overlay.innerHTML='<div class="rich-viewer-bar"><span>'+E(figure?'图表查看':element.alt||'图片查看')+'</span><div><button data-viewer="minus" aria-label="缩小">−</button><span class="rich-zoom">100%</span><button data-viewer="plus" aria-label="放大">＋</button><button data-viewer="fit">适应窗口</button><button data-viewer="reset">原始大小</button>'+(figure?'<button data-viewer="png">下载 PNG</button><button data-viewer="svg">下载 SVG</button>':'')+'<button data-viewer="close">关闭</button></div></div><div class="rich-viewer-stage"><div class="rich-viewer-canvas"></div></div>';
 const canvas=overlay.querySelector('.rich-viewer-canvas');if(svg)canvas.innerHTML=svg;else{const image=element.cloneNode();image.removeAttribute('loading');image.removeAttribute('tabindex');canvas.append(image)}
 document.body.append(overlay);const stage=overlay.querySelector('.rich-viewer-stage'),content=canvas.firstElementChild;
 const viewBox=content.viewBox?.baseVal;const dimensions={width:viewBox?.width||content.naturalWidth||element.naturalWidth||1000,height:viewBox?.height||content.naturalHeight||element.naturalHeight||800};
 richViewer={overlay,before,stage,canvas,content,dimensions,scale:1,figure};richViewerZoom('fit');overlay.querySelector('[data-viewer="close"]').focus({preventScroll:true});
 let drag=null;stage.addEventListener('pointerdown',ev=>{if(ev.button!==0)return;drag={x:ev.clientX,y:ev.clientY,left:stage.scrollLeft,top:stage.scrollTop};stage.setPointerCapture(ev.pointerId);stage.classList.add('dragging')});
 stage.addEventListener('pointermove',ev=>{if(drag){stage.scrollLeft=drag.left+drag.x-ev.clientX;stage.scrollTop=drag.top+drag.y-ev.clientY}});stage.addEventListener('pointerup',()=>{drag=null;stage.classList.remove('dragging')});
 stage.addEventListener('wheel',ev=>{if(ev.ctrlKey){ev.preventDefault();richViewerZoom(ev.deltaY<0?'plus':'minus')}},{passive:false});
}
function richViewerZoom(action){
 const v=richViewer;if(!v)return;v.scale=action==='fit'?Math.min(1,(v.stage.clientWidth-80)/v.dimensions.width,(v.stage.clientHeight-80)/v.dimensions.height):action==='reset'?1:Math.max(.05,Math.min(8,v.scale*(action==='plus'?1.25:.8)));
 v.canvas.style.width=v.dimensions.width*v.scale+'px';v.canvas.style.height=v.dimensions.height*v.scale+'px';v.content.style.width='100%';v.content.style.height='100%';v.content.style.maxWidth='none';v.overlay.querySelector('.rich-zoom').textContent=Math.round(v.scale*100)+'%';
}
function richCloseViewer(){const before=richViewer?.before;richViewer?.overlay.remove();richViewer=null;if(before?.isConnected)before.focus({preventScroll:true})}
async function richDownloadFigure(figure,type){
 if(!figure?._richSvg){toast('图表生成完成后可以下载');return}
 const index=[...figure.closest('.markdown').querySelectorAll('.rich-diagram')].indexOf(figure)+1;
 const name=(state.page==='workspace'?current()?.name:project()?.name)||'提示词';let value=figure._richSvg;
 if(type==='png'){
  const xml=new DOMParser().parseFromString(value,'image/svg+xml'),svg=xml.documentElement,box=svg.viewBox.baseVal;
  const width=Math.ceil(box.width||1200),height=Math.ceil(box.height||800),scale=Math.min(2,Math.sqrt(32_000_000/(width*height)),16000/width,16000/height);
  svg.setAttribute('width',String(width));svg.setAttribute('height',String(height));svg.style.maxWidth='none';
  const blob=new Blob([new XMLSerializer().serializeToString(svg)],{type:'image/svg+xml;charset=utf-8'}),url=URL.createObjectURL(blob);
  try{const image=new Image();await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=()=>reject(Error('图表图片生成失败'));image.src=url});
   const canvas=document.createElement('canvas');canvas.width=Math.max(1,Math.round(width*scale));canvas.height=Math.max(1,Math.round(height*scale));const context=canvas.getContext('2d');context.fillStyle='#ffffff';context.fillRect(0,0,canvas.width,canvas.height);context.drawImage(image,0,0,canvas.width,canvas.height);value=canvas.toDataURL('image/png');
  }finally{URL.revokeObjectURL(url)}
 }
 const result=await window.pywebview.api.export_preview_image(name+'-图'+index+'.'+type,value);if(!result.ok)throw Error(result.error);if(!result.cancelled)toast('图表已保存：'+result.path);
}
const richOriginalExportMd=exportMd;
exportMd=()=>{
 const raw=bodyOf(current(),activeVersion());if(!raw.includes('assets/ps-'))return richOriginalExportMd();
 modal('导出提示词','<p>正文包含本地图片。建议导出包含 Markdown 与图片文件夹的 ZIP 包，解压后保持相对位置。</p><p class="muted">普通 Markdown 保留原文和图片引用，不包含图片文件。</p>','<button data-action="close-modal">返回</button><button data-action="rich-export-raw">仅 Markdown</button><button class="primary" data-action="rich-export-bundle">Markdown＋图片</button>');
};
window.addEventListener('click',ev=>{
 const richButton=ev.target.closest('[data-rich]'),viewerButton=ev.target.closest('[data-viewer]'),action=ev.target.closest('[data-action]')?.dataset.action;
 if(ev.target.matches('.rich-image')){ev.preventDefault();ev.stopImmediatePropagation();richOpenViewer(ev.target);return}
 if(richButton){ev.preventDefault();ev.stopImmediatePropagation();const figure=richButton.closest('.rich-diagram'),kind=richButton.dataset.rich;if(kind==='enlarge')richOpenViewer(richButton);else if(kind==='source'){const details=figure.querySelector('details');details.open=!details.open}else richDownloadFigure(figure,kind).catch(e=>toast(e.message));return}
 if(viewerButton){ev.preventDefault();ev.stopImmediatePropagation();const kind=viewerButton.dataset.viewer;if(kind==='close')richCloseViewer();else if(['png','svg'].includes(kind))richDownloadFigure(richViewer.figure,kind).catch(e=>toast(e.message));else richViewerZoom(kind);return}
 if(!['rich-insert-image','rich-export-bundle','rich-export-raw','export-combo'].includes(action))return;
 if(action==='export-combo'&&!comboBody().includes('assets/ps-'))return;
 ev.preventDefault();ev.stopImmediatePropagation();
 if(action==='rich-insert-image'){const context=richInsertionContext();if(context)window.pywebview.api.import_image().then(result=>richInsertAsset(context,result,result.name)).catch(e=>toast(e.message))}
 else if(action==='rich-export-raw'){richOriginalExportMd();closeModal()}
 else{const combination=action==='export-combo',name=combination?project().name+'-项目组合':current().name+'-'+(state.historyVersion?'V'+state.historyVersion:'草稿'),raw=combination?comboBody():bodyOf(current(),activeVersion());
  window.pywebview.api.export_markdown_bundle(name,raw,db.assets).then(result=>{if(!result.ok)throw Error(result.error);if(!result.cancelled){toast('文件包已保存：'+result.path);if(!combination)closeModal()}}).catch(e=>toast(e.message))}
},true);
window.addEventListener('keydown',ev=>{
 if(richViewer){if(ev.key==='Escape'){ev.preventDefault();ev.stopImmediatePropagation();richCloseViewer()}else if(ev.key==='Tab'){const buttons=[...richViewer.overlay.querySelectorAll('button')],first=buttons[0],last=buttons.at(-1);if(ev.shiftKey&&document.activeElement===first){ev.preventDefault();last.focus()}else if(!ev.shiftKey&&document.activeElement===last){ev.preventDefault();first.focus()}}return}
 if(ev.target.matches('.rich-image')&&['Enter',' '].includes(ev.key)){ev.preventDefault();ev.stopImmediatePropagation();richOpenViewer(ev.target)}
},true);
const richOldValidate=validateData;
validateData=(data,seen=new Set())=>{
 if(!richOldValidate(data,seen))return false;
 let valid=true;const check=value=>{if(!valid)return;if(typeof value==='string'){for(const m of value.matchAll(/!\[[^\]\n]*\]\(assets\/(ps-[a-f0-9]{64}\.(?:png|jpg|webp|gif))\)/g))if(!data.assets[m[1]])valid=false}else if(Array.isArray(value))value.forEach(check);else if(value&&typeof value==='object')for(const [key,item]of Object.entries(value))if(!['assets','recoverySnapshots'].includes(key))check(item)};check(data);return valid;
};
window.richAPI={render:md,hydrate:richHydrate,renderDiagram:richRenderDiagram,insertFiles:richInsertFiles,insertionContext:richInsertionContext,insertAsset:richInsertAsset,downloadFigure:richDownloadFigure,getScrollTarget:richTargetForSource};
decorateDesktop();
