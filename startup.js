'use strict';
window.desktopErrors=[];
window.loadPreviewResource=async name=>{
 const first=await window.pywebview.api.read_preview_resource(name,0),chunks=[first.text];
 for(let i=1;i<first.chunks;i++)chunks.push((await window.pywebview.api.read_preview_resource(name,i)).text);
 return chunks.join('');
};
window.addEventListener('error',()=>window.desktopErrors.push({stage:'interface'}));
window.__startupDone=(async()=>{
 let stage='bridge';
 try{
  if(!window.pywebview?.api)await new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>reject(Error('启动接口未就绪')),15000);
   window.addEventListener('pywebviewready',()=>{clearTimeout(timer);resolve()},{once:true});
  });
  stage='data';
  const meta=await window.pywebview.api.begin_bootstrap();
  if(!meta.ok)throw Error(meta.error);
  const chunks=[];
  for(let i=0;i<meta.chunks;i++)chunks.push(await window.pywebview.api.read_bootstrap_chunk(i));
  let workspaceText=chunks.join('');
  if(meta.compressed){const bytes=Uint8Array.from(atob(workspaceText),c=>c.charCodeAt(0));workspaceText=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate'))).text()}
  window.DESKTOP_BOOT=JSON.parse(workspaceText);
  if(window.DESKTOP_BOOT.reliabilityCheck)window.__loadedWorkspace=JSON.stringify(window.DESKTOP_BOOT.data);
  stage='interface';
  for(const name of ['markdown-it.min.js','highlight.min.js']){
   const script=document.createElement('script');script.textContent=await window.loadPreviewResource(name);document.body.append(script);
  }
  for(const text of window.__uiScripts){
   const script=document.createElement('script');script.textContent=text;document.body.append(script);
   if(window.desktopErrors.length)throw Error('界面初始化失败');
  }
  delete window.__uiScripts;
 }catch(error){
  window.__startupFailed=stage;
  window.pywebview?.api.ui_failed(stage).catch(()=>{});
 }
})();
