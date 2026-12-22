'use strict';
/* Native disk bridge; UI continues to use the reviewed project/version model. */
let diskRevision=window.DESKTOP_BOOT.revision, saveTimer, pendingSave=false, saving=false;
let saveChain=Promise.resolve(), lastSaveError='', savedAt='';
const dataDirectory=window.DESKTOP_BOOT.directory;
const desktopReady=new Promise(resolve=>{
 if(window.pywebview?.api)resolve();else window.addEventListener('pywebviewready',resolve,{once:true});
});
function saveIndicator(message,failed=false){
 const el=document.getElementById('saveStatus');if(el&&!state.historyVersion)el.textContent=message;
 let banner=document.getElementById('diskSaveError');
 if(failed){if(!banner){banner=document.createElement('div');banner.id='diskSaveError';banner.className='save-error';document.body.append(banner)}banner.textContent='保存失败：'+message+'。当前编辑仍在窗口中，可以重试或导出。';const retry=document.createElement('button');retry.textContent='重试保存';retry.dataset.action='retry-save';banner.append(retry)}
 else if(!lastSaveError)banner?.remove();
}
function enqueueSave(reason='edit',snapshot=null){
 clearTimeout(saveTimer);
 if(!pendingSave&&!snapshot)return saveChain;
 const candidate=snapshot||deep(enrich(db));pendingSave=false;
 saveChain=saveChain.catch(()=>{}).then(async()=>{
  await desktopReady;saving=true;saveIndicator('正在保存到本地…');
  try{
   const result=await window.pywebview.api.save_workspace(candidate,diskRevision,reason);
   if(!result.ok)throw Error(result.error);
   diskRevision=result.revision;savedAt=result.savedAt;lastSaveError='';saveIndicator(pendingSave?'待保存…':'草稿已保存到本地 · '+new Date().toLocaleTimeString('zh-CN'));
  }catch(error){lastSaveError=error.message||String(error);pendingSave=true;saveIndicator(lastSaveError,true);throw error}
  finally{saving=false}
 });
 return saveChain;
}
persist=()=>{pendingSave=true;clearTimeout(saveTimer);saveTimer=setTimeout(()=>enqueueSave().catch(()=>{}),160);queueMicrotask(()=>saveIndicator('待保存到本地…'));return true};
async function flushWorkspace(){while(pendingSave)await enqueueSave();await saveChain;if(lastSaveError)throw Error(lastSaveError);return true}
window.flushWorkspace=flushWorkspace;
const desktopPresentation=applyPresentation;
let nativeCaptionTheme=null;
applyPresentation=()=>{desktopPresentation();const theme=db.settings.theme;if(nativeCaptionTheme!==theme){nativeCaptionTheme=theme;desktopReady.then(()=>window.pywebview.api.set_window_theme(theme)).catch(()=>{nativeCaptionTheme=null})}};
download=async(name,text)=>{try{await desktopReady;const result=await window.pywebview.api.export_file(name,text);if(!result.ok)throw Error(result.error);if(!result.cancelled)toast('文件已保存：'+result.path)}catch(error){toast('导出失败：'+error.message)}};
restorePayload=async(candidate)=>{
 const data=candidate?.format==='prompt-studio-workspace'?candidate.data:candidate;
 if(!validBackup(data))throw Error('数据包内容、图片或引用不完整');
 await flushWorkspace();const replacement=enrich(deep(data)),old=deep(db);old.recoverySnapshots=[];
 replacement.settings.navigationCollapsed??=false;delete replacement.settings.moduleSidebarCollapsed;
 replacement.recoverySnapshots.push({id:uid(),label:'完整恢复前工作区',time:now(),data:old});
 replacement.recoverySnapshots=replacement.recoverySnapshots.slice(-replacement.settings.backupKeep);
 // UI changes only after the database transaction has committed.
 await enqueueSave('restore',replacement);db=replacement;
 state.searchFilters={};state.projectFilters={};state.libraryFilters={};state.page='projects';state.project=db.projects[0]?.id;
 state.owner='project';state.fullscreen=false;state.view=db.settings.defaultView;uiResetNavigation();render();return true;
};
const originalSaveVersion=saveVersion;
saveVersion=()=>{const e=current();if(!e)return;const previous=e.versions.length;originalSaveVersion();if(e.versions.length>previous){const v=e.versions.at(-1);v.metadata={productTypes:deep(e.productTypes||[]),audiences:deep(e.audiences||[]),directions:deep(e.directions||[]),purpose:e.purpose,platform:e.platform,scenes:deep(e.scenes||[]),customDimensions:deep(e.customDimensions||{})};v.variableDefinitions=deep(db.variableDefs);persist()}};

const originalRender=render;
render=()=>{originalRender();decorateDesktop();};
function decorateDesktop(){
 document.title='提示词工作室';document.querySelector('.prototype-ribbon').textContent='Windows 客户端 · 本地保存';
 const footer=document.querySelector('.sidebarfooter');if(footer){const children=footer.querySelectorAll('.muted');children.forEach(el=>{if(el.textContent.includes('Windows'))el.textContent='个人使用 · 离线工作区'})}
 if(state.page==='settings'){
  const box=document.querySelector('.settingsbox');
  box.querySelectorAll('.settingsrow').forEach(row=>{
   if(row.textContent.includes('恢复原型初始示例'))row.remove();
   const p=row.querySelector('p');if(p?.textContent.includes('正式客户端再实现定时备份'))p.textContent='每天首次编辑前自动备份，恢复工作区前另行备份。';
  });
  box.insertAdjacentHTML('beforeend','<div class="settingsrow"><div><h3>本地数据位置</h3><p class="runtime-path">'+E(dataDirectory)+'</p></div><button data-action="open-data-directory">打开文件夹</button></div><div class="settingsrow"><div><h3>每日编辑前自动备份</h3><p>首次编辑前保留当天的工作区，可从备份恢复。</p></div><input id="autoBackupEnabled" class="toggle" type="checkbox" '+(db.settings.autoBackup?'checked':'')+'></div><div class="settingsrow"><div><h3>磁盘备份</h3><p>每天首次编辑前和导入恢复前的完整数据包。</p></div><button data-action="disk-backups">查看本地备份</button></div>');
  const hint=document.querySelector('.page>.hint');if(hint)hint.textContent='换电脑时：导出完整数据包 → 传输客户端文件夹和数据包 → 在新电脑运行程序并导入。图片、历史和设置一并恢复。';
 }
 if(state.page==='workspace'&&current()){
  document.querySelector('.entryactions')?.insertAdjacentHTML('afterbegin','<button class="small quiet" data-action="configure-variables">变量配置</button><button class="small quiet danger" data-action="delete-entry">删除</button>');
 }
 if(state.page==='combo')document.querySelector('.page>.row>.row')?.insertAdjacentHTML('afterbegin','<button data-action="export-module-pack">导出模块文件包</button>');
 if(lastSaveError)saveIndicator(lastSaveError,true);
 else if(pendingSave||saving)saveIndicator(saving?'正在保存到本地…':'待保存到本地…');
}
function openVariableConfig(){
 const variables=parseVars(bodyOf(current()));state.variableConfig=variables;
 modal('变量名称与说明',variables.length?variables.map((v,i)=>'<div class="variable-editor-row"><label>'+E(v.key)+'<input id="var-name-'+i+'" value="'+E(db.variableDefs[v.key]||v.key)+'"></label><code>'+E(v.expression)+'</code></div>').join(''):'<p class="hint">当前正文未识别到变量。可使用 ${...} 或 {{...}} 格式。</p>', '<button data-action="close-modal">取消</button><button class="primary" data-action="save-variable-config">保存显示名称</button>',true);
}
toggleImportSkill=()=>{const module=document.getElementById('importModule').value;const skill=state.owner==='library'||state.page==='library'?module==='技能':project()?.moduleKinds[module]==='skill';document.getElementById('importAdmission').hidden=!skill};
const nativeImportModal=importModal;
importModal=()=>{nativeImportModal();document.getElementById('filename')?.insertAdjacentHTML('afterend','<select id="importEncoding" aria-label="文件编码" style="width:110px"><option value="utf-8">UTF-8</option><option value="gb18030">GB18030</option><option value="utf-16">UTF-16</option></select>');toggleImportSkill()};
async function loadBackup(name=null){const result=await window.pywebview.api.import_backup(name);if(!result.ok)throw Error(result.error);if(result.cancelled)return;previewRestore({format:'prompt-studio-workspace',version:2,data:result.data})}
document.addEventListener('click',async ev=>{
 const button=ev.target.closest('[data-action]');if(!button)return;const action=button.dataset.action;
 const actions=['choose-file','import-backup','open-data-directory','disk-backups','load-disk-backup','configure-variables','save-variable-config','delete-entry','confirm-delete-entry','export-module-pack','confirm-import','reset-demo','retry-save'];
 if(!actions.includes(action))return;ev.preventDefault();ev.stopImmediatePropagation();
 try{
  await desktopReady;
  if(action==='retry-save')await flushWorkspace();
  else if(action==='choose-file'){
   const result=await window.pywebview.api.import_prompt(document.getElementById('importEncoding')?.value||'utf-8');
   if(!result.ok)throw Error(result.error);if(!result.cancelled){document.getElementById('importName').value=result.name;document.getElementById('importBody').value=result.text;document.getElementById('filename').textContent=result.filename;document.getElementById('importVars').textContent='识别到 '+parseVars(result.text).length+' 个变量';state.pendingPromptImages=result.assets||{};const error=document.getElementById('importError');if(result.missingImages?.length)error.innerHTML='<p class="error">以下本地图片未找到或无法读取，请检查路径：'+result.missingImages.map(E).join('、')+'</p>'}
  }else if(action==='import-backup')await loadBackup();
  else if(action==='open-data-directory')await window.pywebview.api.open_data_directory();
  else if(action==='disk-backups'){
   const rows=await window.pywebview.api.list_backups();modal('本地自动备份',rows.length?rows.map(row=>'<div class="versionitem backup-list"><div>'+E(row.name)+'<p class="muted">'+Math.round(row.size/1024)+' KB</p></div><button data-action="load-disk-backup" data-name="'+E(row.name)+'">恢复</button></div>').join(''):'<p class="hint">每天首次编辑前会生成完整备份。</p>','<button data-action="close-modal">关闭</button>',true);
  }else if(action==='load-disk-backup')await loadBackup(button.dataset.name);
  else if(action==='configure-variables')openVariableConfig();
  else if(action==='save-variable-config'){
   state.variableConfig.forEach((v,i)=>{db.variableDefs[v.key]=document.getElementById('var-name-'+i).value.trim()||v.key});persist();closeModal();render();
  }else if(action==='delete-entry')modal('删除提示词','<p>删除“'+E(current().name)+'”及其版本历史，已保存组合会保留正文快照。删除前保存恢复点。</p>','<button data-action="close-modal">取消</button><button class="danger" data-action="confirm-delete-entry">删除提示词</button>');
  else if(action==='confirm-delete-entry'){
   await flushWorkspace();const e=current(),snapshot=deep(db);snapshot.recoverySnapshots=[];db.recoverySnapshots.push({id:uid(),label:'删除提示词：'+e.name,time:now(),data:snapshot});db.recoverySnapshots=db.recoverySnapshots.slice(-db.settings.backupKeep);
   if(state.owner==='project')archiveProjectEntry(project(),e);
   else{for(const p of db.projects)for(const c of p.combos)for(const item of c.items)if(item.id===e.id&&!item.archived&&!p.entries.some(entry=>entry.id===e.id)){item.archived=true;item.sourceSnapshot=deep(e)}db.library=db.library.filter(r=>r.id!==e.id)}
   state.entry=entries().find(entry=>entry.module===state.module)?.id||null;persist();closeModal();render();
  }else if(action==='export-module-pack'){
   await flushWorkspace();const result=await window.pywebview.api.export_modules(project().name,selectedCombo(),db.assets);if(!result.ok)throw Error(result.error);if(!result.cancelled)toast('模块文件包已保存：'+result.path);
  }else if(action==='confirm-import'){
   const name=document.getElementById('importName').value.trim(),body=document.getElementById('importBody').value,module=document.getElementById('importModule').value;
   if(!name||!body.trim()){document.getElementById('importError').innerHTML='<p class="error">请填写名称和正文。</p>';return}
   const library=state.owner==='library'||state.page==='library',skill=library?module==='技能':project()?.moduleKinds[module]==='skill';
   const tags=[...new Set(splitValues(document.getElementById('importTags').value))];ensureValues('tags',tags);
   const e={id:uid(),name,module,body,admission:skill?document.getElementById('importSkillAdmission').value:'',kind:skill?'skill':'text',tags,versions:[],recoveries:[]};
   if(library){db.library.push(e);state.owner='library'}else{project().entries.push(e);state.owner='project'}
   Object.assign(db.assets,state.pendingPromptImages||{});state.pendingPromptImages={};enrich(db);state.page='workspace';state.entry=e.id;state.module=e.module;state.section='body';state.historyVersion=null;state.query='';persist();closeModal();render();
  }
 }catch(error){toast(error.message)}
},true);
document.addEventListener('change',ev=>{if(ev.target.id==='autoBackupEnabled'){db.settings.autoBackup=ev.target.checked;persist()}},true);
let desktopClosing=false,closeOverlayTimer;
function cancelDesktopClose(message){desktopClosing=false;document.body.inert=false;window.__desktopCloseState='failed';clearTimeout(closeOverlayTimer);document.getElementById('closingWorkspace')?.remove();toast('暂未关闭，编辑内容仍保留：'+message)}
window.addEventListener('desktop-close-cancel',()=>cancelDesktopClose('保存尚未完成，请稍后重试关闭'));
window.chrome?.webview?.addEventListener('message',event=>{
 if(event.data?.type==='close')window.dispatchEvent(new CustomEvent('desktop-close',{detail:event.data}));
 else if(event.data?.type==='close-cancel')window.dispatchEvent(new Event('desktop-close-cancel'));
});
window.addEventListener('desktop-close',async event=>{
 const requestId=event.detail?.requestId;
 if(typeof finishPromptName==='function')finishPromptName({blur:true});
 if(desktopClosing)return;desktopClosing=true;window.__desktopCloseState='saving';document.body.inert=true;
 closeOverlayTimer=setTimeout(()=>{const overlay=document.createElement('div');overlay.id='closingWorkspace';overlay.className='close-overlay';overlay.setAttribute('role','status');overlay.textContent='正在保存并关闭…';document.body.append(overlay)},120);
 let timeout;
 try{
  await Promise.race([flushWorkspace(),new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error('保存尚未完成，请稍后重试关闭')),12000)})]);
  window.__desktopCloseState='ready';
  await window.pywebview.api.close_completed(requestId,true);
 }catch(error){
  cancelDesktopClose(error.message);
  await window.pywebview.api.close_completed(requestId,false);
 }finally{clearTimeout(timeout);clearTimeout(closeOverlayTimer)}
});
window.addEventListener('blur',()=>{if(pendingSave)enqueueSave().catch(()=>{})});
desktopReady.then(async()=>{state.page='projects';state.project=db.projects[0]?.id;state.owner='project';uiResetNavigation();render();window.__desktopReady=true;await window.pywebview.api.ui_ready()}).catch(()=>window.pywebview.api.ui_failed('interface'));
window.desktopAPI={flush:flushWorkspace,restore:restorePayload,getData:()=>deep(db),getRevision:()=>diskRevision};
