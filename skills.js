'use strict';
/* Skill packages: import, read, edit and export without rewriting original YAML. */
let skillCache=null,skillLoading=null,skillToken=null,skillCandidates=[],skillDraft='',skillDirty=false,skillFileState=null,skillPicking=false;
let skillAxes=[];
const skillSelected=new Set();

function skillSize(bytes){if(bytes<1024)return bytes+' B';if(bytes<1024*1024)return (bytes/1024).toFixed(bytes<10240?1:0)+' KB';return (bytes/1024/1024).toFixed(1)+' MB'}
function skillDate(value){if(!value)return'';const d=new Date(value);return isNaN(d)?value:d.toLocaleDateString('zh-CN')}
/* Frontmatter is metadata for the tool, not body copy; the editor keeps it. */
function skillBody(text){
 const lines=text.replace(/^\ufeff/,'').split('\n');
 if(!lines.length||lines[0].trim()!=='---')return text;
 const end=lines.findIndex((line,index)=>index>0&&['---','...'].includes(line.trim()));
 return end>0?lines.slice(end+1).join('\n'):text;
}
function skillApi(){return window.pywebview?.api}
async function skillLoad(force=false){
 if(skillCache&&!force)return skillCache;
 if(skillLoading)return skillLoading;
 skillLoading=(async()=>{
  try{
   const result=await skillApi().skills_list();
   if(!result.ok)throw Error(result.error);
   skillCache=result.skills;
   const axes=await skillApi().skills_dimensions();
   if(axes.ok)skillAxes=axes.dimensions;
  }finally{skillLoading=null}
  return skillCache;
 })();
 return skillLoading;
}
function skillCurrent(){return skillCache?.find(s=>s.id===state.skill)||null}
function skillAxisValues(id){return skillAxes.find(a=>a.id===id)?.values||[]}
function skillAxisName(id){return skillAxes.find(a=>a.id===id)?.name||id}
function skillCategories(skill){return skill.categories&&typeof skill.categories==='object'?skill.categories:{}}
function skillCategoryLabels(skill){
 return skillAxes.flatMap(axis=>(skillCategories(skill)[axis.id]||[]).map(value=>({axis:axis.name,value})));
}
function skillMatches(skill){
 const query=(state.skillQuery||'').trim().toLowerCase();
 if(query&&![skill.name,skill.description,skill.folder,skill.source,(skill.tags||[]).join(' '),
   skillCategoryLabels(skill).map(v=>v.value).join(' ')].join('\n').toLowerCase().includes(query))return false;
 const filters=state.skillFilters||{};
 return Object.entries(filters).every(([id,value])=>{
  if(!value)return true;
  if(id==='tags')return (skill.tags||[]).includes(value);
  return (skillCategories(skill)[id]||[]).includes(value);
 });
}
function skillFilterBar(){
 const filters=state.skillFilters||{};
 const selects=skillAxes.map(axis=>'<label class="skill-filter"><span>'+E(axis.name)+'</span><select data-skill-filter="'+E(axis.id)+'"><option value="">全部</option>'+axis.values.map(v=>'<option '+(filters[axis.id]===v?'selected':'')+'>'+E(v)+'</option>').join('')+'</select></label>').join('');
 const tags=[...new Set(skillCache?.flatMap(s=>s.tags||[])||[])];
 const tagSelect=tags.length?'<label class="skill-filter"><span>标签</span><select data-skill-filter="tags"><option value="">全部</option>'+tags.map(v=>'<option '+(filters.tags===v?'selected':'')+'>'+E(v)+'</option>').join('')+'</select></label>':'';
 return '<div class="skill-filters">'+selects+tagSelect+'<button class="small quiet" data-action="skill-manage-dimensions">管理分类</button><button class="small quiet" data-action="skill-clear-filters">清空筛选</button></div>';
}

function renderSkillsPage(){
 if(state.skill&&skillCache?.some(s=>s.id===state.skill))renderSkillDetail();
 else{state.skill=null;renderSkillList()}
}
function renderSkillList(){
 skillApplyFocus();
 header('工作区 / <b>Skills 包</b>');
 document.getElementById('content').innerHTML='<div class="page"><div class="row spread page-title-actions"><div><h1 class="pagetitle">Skills 包</h1><p class="pageintro">收藏可直接安装的 skill 文件夹。导入保持原目录与文件字节，导出可原样使用。</p></div><div class="row"><button data-action="skill-import-folder">导入文件夹</button><button class="primary" data-action="skill-import">＋ 导入 skill</button></div></div><div class="skill-toolbar"><input id="skillSearch" class="grow" placeholder="搜索名称、描述、标签或来源…" aria-label="搜索 skill" value="'+E(state.skillQuery||'')+'"><span class="tag" id="skillCount"></span></div><div id="skillFilters">'+skillFilterBar()+'</div><div id="skillsBody"><div class="skill-empty">正在读取本地 Skills…</div></div></div>';
 paintSkillList();
 skillLoad().then(()=>{
  const bar=document.getElementById('skillFilters');if(bar)bar.innerHTML=skillFilterBar();
  paintSkillList();
 }).catch(error=>{
  const body=document.getElementById('skillsBody');
  if(body)body.innerHTML='<div class="skill-empty"><h3>无法读取 Skills</h3><p>'+E(error.message)+'</p></div>';
 });
}
function paintSkillList(){
 const body=document.getElementById('skillsBody');if(!body)return;
 if(!skillCache)return;
 const rows=skillCache.filter(skillMatches);
 const count=document.getElementById('skillCount');
 if(count)count.textContent=skillCache.length+' 个 skill'+(rows.length!==skillCache.length?' · 匹配 '+rows.length:'');
 const batch=skillSelected.size?'<div class="skill-batchbar"><strong>已选 '+skillSelected.size+' 个</strong><span class="muted">导出后可直接放进工具的 skills 目录</span><button class="small" data-action="skill-export-selected">导出所选</button><button class="small quiet" data-action="skill-clear-selection">取消选择</button></div>':'';
 if(!rows.length){
  body.innerHTML=batch+'<div class="skill-empty"><h3>'+(skillCache.length?'没有匹配的 skill':'还没有收藏 skill')+'</h3><p>'+(skillCache.length?'换个关键词，或清空搜索与分类筛选。':'把下载的 .zip、单个 SKILL.md，或整个 skill 文件夹导进来。')+'</p>'+(skillCache.length?'':'<div class="gap"></div><button class="primary" data-action="skill-import">＋ 导入第一个 skill</button>')+'</div>';
  return;
 }
 body.innerHTML=batch+'<div class="cards">'+rows.map(s=>{
  const checked=skillSelected.has(s.id);
  const labels=skillCategoryLabels(s);
  return '<article class="skill-card selectable"><label class="skill-check" title="选择导出"><input type="checkbox" data-skill-select="'+E(s.id)+'" '+(checked?'checked':'')+'></label><div><h3>'+E(s.name)+'</h3><div class="skill-desc">'+E(s.description||'（SKILL.md 没有 description，部分工具可能不会自动调用）')+'</div></div><div class="skill-meta"><span class="skill-badge">'+s.fileCount+' 个文件</span><span class="skill-badge">'+skillSize(s.bytes)+'</span>'+(s.hasScripts?'<span class="skill-badge warn">含脚本</span>':'')+(s.license?'<span class="skill-badge ok">'+E(s.license)+'</span>':'')+(s.source?'<span class="skill-badge">'+E(s.source.slice(0,24))+'</span>':'')+(labels.length?labels.map(v=>'<span class="skill-badge ok">'+E(v.value)+'</span>').join(''):'<span class="skill-badge">未分类</span>')+'</div>'+((s.tags||[]).length?'<div class="project-meta">'+s.tags.map(t=>'<span class="tag">'+E(t)+'</span>').join('')+'</div>':'')+'<div class="skill-meta">导入于 '+E(skillDate(s.importedAt))+'</div><div class="skill-actions"><button class="small" data-action="skill-open" data-id="'+E(s.id)+'">打开阅读 ↗</button><button class="small quiet" data-action="skill-export" data-id="'+E(s.id)+'">导出</button><button class="small quiet danger" data-action="skill-delete" data-id="'+E(s.id)+'">删除</button></div></article>';
 }).join('')+'</div>';
}
function renderSkillDetail(){
 const s=skillCurrent();if(!s){state.skill=null;renderSkillList();return}
 skillApplyFocus();
 const file=state.skillFile&&s.files.some(f=>f.path===state.skillFile)?state.skillFile:s.files.find(f=>f.path===s.skillFile)?.path||s.files[0]?.path||'SKILL.md';
 if(state.skillFile!==file){state.skillFile=file;skillDirty=false;skillDraft='';skillFileState=null}
 header('Skills 包 / <b>'+E(s.name)+'</b>');
 const view=state.skillView==='preview'?'preview':state.skillView==='source'?'source':'split';
 const labels=skillCategoryLabels(s);
 document.getElementById('content').innerHTML='<div class="page skill-detail"><button class="small quiet skill-back" data-action="skill-close">← 返回 Skills 列表</button><div class="skill-head"><div><h1>'+E(s.name)+'</h1><div class="skill-sub">'+E(s.description||'没有 description')+'</div><div class="skill-facts"><span class="skill-badge">'+s.fileCount+' 个文件</span><span class="skill-badge">'+skillSize(s.bytes)+'</span><span class="skill-badge">目录 '+E(s.folder)+'</span>'+(s.hasScripts?'<span class="skill-badge warn">含可执行脚本，只存档不运行</span>':'')+(s.license?'<span class="skill-badge ok">'+E(s.license)+'</span>':'')+(s.source?'<span class="skill-badge">来源 '+E(s.source.slice(0,40))+'</span>':'')+'</div>'+(labels.length?'<div class="project-meta" style="margin-top:8px">'+labels.map(v=>'<span class="tag purple">'+E(v.value)+'</span>').join('')+'</div>':'')+((s.tags||[]).length?'<div class="project-meta" style="margin-top:6px">'+s.tags.map(t=>'<span class="tag">'+E(t)+'</span>').join('')+'</div>':'')+'</div><div class="row"><button class="small" data-action="skill-meta" data-id="'+E(s.id)+'">编辑信息与分类</button><button class="small" data-action="skill-export" data-id="'+E(s.id)+'">导出原始包</button><button class="small quiet danger" data-action="skill-delete" data-id="'+E(s.id)+'">删除</button></div></div><div class="skill-body"><aside class="skill-files"><div class="eyebrow">包内文件</div>'+s.files.map(f=>'<button class="'+(f.path===file?'active':'')+'" data-action="skill-file" data-path="'+E(f.path)+'"><span>'+E(f.path)+'</span><span class="size">'+skillSize(f.bytes)+'</span></button>').join('')+'</aside><section class="skill-editorwrap"><div class="skill-readbar"><span class="path" title="'+E(file)+'">'+E(file)+'</span><button class="small quiet '+(view==='source'?'active':'')+'" data-action="skill-view" data-view="source">原文</button><button class="small quiet '+(view==='preview'?'active':'')+'" data-action="skill-view" data-view="preview">预览</button><button class="small quiet '+(view==='split'?'active':'')+'" data-action="skill-view" data-view="split">分屏</button><button class="small quiet" data-action="skill-full" title="全屏阅读（F11）">'+(state.skillFull?'退出全屏':'全屏')+'</button><button class="small primary" data-action="skill-save" id="skillSaveBtn" '+(skillDirty?'':'disabled')+'>保存修改</button></div><div id="skillFileBody" class="skill-split '+(view==='split'?'':'single')+'"><div class="skill-notice">正在读取文件…</div></div></section></div></div>';
 skillApplyView(view);
 loadSkillFile(file);
}
function skillApplyFocus(){
 const active=!!(state.skill&&state.skillFull);
 document.body.classList.toggle('skill-focus',active);
}
function skillFullscreen(value){
 state.skillFull=!!value;
 if(state.skillFull)state.skillView='preview';
 render();
}
function skillApplyView(view){
 const wrap=document.getElementById('skillFileBody');if(!wrap)return;
 wrap.classList.toggle('single',view!=='split');
 const editor=wrap.querySelector('textarea'),preview=wrap.querySelector('.skill-preview');
 if(editor)editor.hidden=view==='preview';
 if(preview)preview.hidden=view==='source';
}
async function loadSkillFile(path){
 const s=skillCurrent();if(!s)return;
 const body=document.getElementById('skillFileBody');if(!body)return;
 try{
  const result=await skillApi().skills_read(s.id,path);
  if(!result.ok)throw Error(result.error);
  if(state.skillFile!==path)return;
  if(result.binary){
   skillFileState={binary:true,path};
   body.innerHTML='<div class="skill-notice"><strong>'+E(path)+'</strong><br>二进制文件，'+skillSize(result.bytes)+'。客户端只保存原始字节，不在这里预览或执行。</div>';
   const save=document.getElementById('skillSaveBtn');if(save)save.disabled=true;
   return;
  }
  skillFileState={binary:false,path,text:result.text};
  skillDraft=result.text;skillDirty=false;
  const view=state.skillView==='preview'?'preview':state.skillView==='source'?'source':'split';
  body.innerHTML='<textarea id="skillSource" spellcheck="false" aria-label="skill 原文"></textarea><div class="skill-preview"><div class="markdown" id="skillPreview"></div></div>';
  const editor=document.getElementById('skillSource');
  editor.value=result.text;
  document.getElementById('skillPreview').innerHTML=md(skillBody(result.text),'');
  skillApplyView(view);
  if(result.truncated)document.getElementById('skillPreview').insertAdjacentHTML('afterbegin','<div class="hint">文件较大，这里只显示前 2 MB；保存会以编辑器内容为准。</div>');
  editor.addEventListener('input',()=>{
   skillDraft=editor.value;skillDirty=true;document.getElementById('skillSaveBtn').disabled=false;
   document.getElementById('skillPreview').innerHTML=md(skillBody(editor.value),'');
  });
  editor.addEventListener('scroll',()=>{
   const preview=document.querySelector('.skill-preview');if(!preview)return;
   const ratio=editor.scrollTop/Math.max(1,editor.scrollHeight-editor.clientHeight);
   preview.scrollTop=ratio*Math.max(0,preview.scrollHeight-preview.clientHeight);
  },{passive:true});
 }catch(error){
  body.innerHTML='<div class="skill-notice">读取失败：'+E(error.message)+'</div>';
 }
}
async function saveSkillText(){
 const s=skillCurrent();if(!s||!skillFileState||skillFileState.binary)return;
 try{
  const result=await skillApi().skills_save_text(s.id,skillFileState.path,skillDraft);
  if(!result.ok)throw Error(result.error);
  skillDirty=false;
  const card=skillCache?.find(x=>x.id===s.id);if(card)Object.assign(card,result.skill);
  document.getElementById('skillSaveBtn').disabled=true;
  toast('已保存到本地 · '+new Date().toLocaleTimeString('zh-CN'));
  renderSkillDetail();
 }catch(error){toast('保存失败：'+error.message)}
}
function skillImportModal(){
 const rows=skillCandidates.map(c=>{
  const checked=c.checked!==false;
  return '<article data-skill-candidate="'+E(c.key)+'"><div class="row spread"><label class="row" style="gap:7px;font-size:13px"><input type="checkbox" data-skill-pick="'+E(c.key)+'" '+(checked?'checked':'')+'> 导入 <strong>'+E(c.name)+'</strong></label><span class="skill-badge">'+c.fileCount+' 个文件</span><span class="skill-badge">'+skillSize(c.bytes)+'</span>'+(c.hasScripts?'<span class="skill-badge warn">含脚本</span>':'')+'</div><div class="skill-mini"><label>名称<input type="text" data-skill-name="'+E(c.key)+'" value="'+E(c.name)+'"></label><label>导出目录名<input type="text" data-skill-folder="'+E(c.key)+'" value="'+E(c.folder)+'"></label><label>标签（逗号分隔）<input type="text" data-skill-tags="'+E(c.key)+'" placeholder="例如：文档，PDF"></label><label>来源备注<input type="text" data-skill-source="'+E(c.key)+'" placeholder="下载网站或作者，可选"></label></div>'+(c.notes||[]).map(n=>'<div class="skill-note">'+E(n)+'</div>').join('')+'<pre>'+E((c.preview||'').slice(0,320))+'</pre></article>';
 }).join('');
 const shared=skillAxes.length?'<div class="skill-shared"><div class="eyebrow">分类（应用到勾选的 skill）</div><div class="skill-mini">'+skillAxes.map(axis=>'<label>'+E(axis.name)+'<select data-import-axis="'+E(axis.id)+'"><option value="">不设置</option>'+axis.values.map(value=>'<option>'+E(value)+'</option>').join('')+'</select></label>').join('')+'<label>补充标签<input type="text" data-import-tags placeholder="逗号分隔，可选"></label></div></div>':'';
 modal('导入 '+(skillCandidates.length>1?skillCandidates.length+' 个 skill':'skill'),
  '<p class="pageintro" style="margin-bottom:12px">确认要保存的内容。原始文件会按字节保存，导出时保持同样的目录结构。</p>'+shared+'<div class="skill-pick">'+rows+'</div><div id="skillImportError"></div>',
  '<button data-action="skill-import-cancel">取消</button><button class="primary" data-action="skill-import-confirm">保存到本地</button>',true);
}
async function confirmSkillImport(){
 const shared=Object.fromEntries([...document.querySelectorAll('[data-import-axis]')].map(select=>[select.dataset.importAxis,select.value]).filter(([,value])=>value));
 const sharedTags=(document.querySelector('[data-import-tags]')?.value||'').split(/[,，\n]/).map(t=>t.trim()).filter(Boolean);
 const selections=[];
 for(const c of skillCandidates){
  const pick=document.querySelector('[data-skill-pick="'+CSS.escape(c.key)+'"]');
  if(!pick||!pick.checked)continue;
  const value=id=>document.querySelector('[data-skill-'+id+'="'+CSS.escape(c.key)+'"]')?.value||'';
  const categories=Object.fromEntries(Object.entries(shared).map(([id,choice])=>[id,[choice]]));
  selections.push({key:c.key,name:value('name').trim(),folder:value('folder').trim(),source:value('source').trim(),
   tags:[...new Set([...value('tags').split(/[,，\n]/).map(t=>t.trim()).filter(Boolean),...sharedTags])],categories});
 }
 if(!selections.length){document.getElementById('skillImportError').innerHTML='<p class="error">请至少选择一个 skill。</p>';return}
 const result=await skillApi().skills_commit(skillToken,selections);
 if(!result.ok){document.getElementById('skillImportError').innerHTML='<p class="error">'+E(result.error)+'</p>';return}
 skillToken=null;skillCandidates=[];closeModal();
 await skillLoad(true);state.page='skills';state.skill=null;render();
 toast('已导入 '+result.created.length+' 个 skill');
}
async function startSkillImport(kind){
 if(skillPicking)return;skillPicking=true;
 try{
  const result=await skillApi().skills_import(kind);
  if(result.cancelled)return;
  if(!result.ok)throw Error(result.error);
  skillToken=result.token;skillCandidates=result.candidates;
  skillCandidates.forEach(c=>{c.checked=true});
  skillImportModal();
 }catch(error){toast('导入失败：'+error.message)}
 finally{skillPicking=false}
}
async function exportSkills(ids){
 if(!ids.length)return;
 try{
  const result=await skillApi().skills_export(ids);
  if(result.cancelled)return;
  if(!result.ok)throw Error(result.error);
  skillSelected.clear();
  toast('已导出 '+result.skills+' 个 skill：'+result.path);
  render();
 }catch(error){toast('导出失败：'+error.message)}
}
function skillMetaModal(id){
 const s=skillCache?.find(x=>x.id===id);if(!s)return;
 const current=skillCategories(s);
 const axes=skillAxes.map(axis=>'<label class="skill-axis-label">'+E(axis.name)+'</label><div class="skill-chips" data-skill-axis="'+E(axis.id)+'">'+axis.values.map(value=>'<label class="skill-chip"><input type="checkbox" value="'+E(value)+'" '+((current[axis.id]||[]).includes(value)?'checked':'')+'>'+E(value)+'</label>').join('')+'</div>').join('');
 modal('编辑 skill 信息','<label>名称</label><input id="skillMetaName" value="'+E(s.name)+'"><label>描述</label><textarea id="skillMetaDesc" rows="4">'+E(s.description||'')+'</textarea>'+axes+'<label>标签<span class="muted">（逗号分隔）</span></label><input id="skillMetaTags" value="'+E((s.tags||[]).join('，'))+'"><label>来源备注</label><input id="skillMetaSource" value="'+E(s.source||'')+'"><label>许可证</label><input id="skillMetaLicense" value="'+E(s.license||'')+'"><p class="pageintro">分类只用于管理器里的筛选，不会写入 SKILL.md；名称与描述也不会改写 frontmatter。</p>','<button data-action="close-modal">取消</button><button class="primary" data-action="skill-meta-save" data-id="'+E(id)+'">保存</button>');
}
async function saveSkillMeta(id){
 const values={name:document.getElementById('skillMetaName').value,description:document.getElementById('skillMetaDesc').value,
  tags:document.getElementById('skillMetaTags').value.split(/[,，\n]/).map(t=>t.trim()).filter(Boolean),
  source:document.getElementById('skillMetaSource').value,license:document.getElementById('skillMetaLicense').value,
  categories:Object.fromEntries([...document.querySelectorAll('[data-skill-axis]')].map(group=>[group.dataset.skillAxis,
   [...group.querySelectorAll('input:checked')].map(box=>box.value)]).filter(([,list])=>list.length))};
 try{
  const result=await skillApi().skills_update(id,values);
  if(!result.ok)throw Error(result.error);
  const card=skillCache?.find(x=>x.id===id);if(card)Object.assign(card,result.skill);
  closeModal();render();toast('已更新');
 }catch(error){toast('保存失败：'+error.message)}
}
function skillDeleteModal(id){
 const s=skillCache?.find(x=>x.id===id);if(!s)return;
 modal('删除 skill','<p style="font-size:13px">删除“'+E(s.name)+'”及其本地文件副本。已经导出到别处的压缩包不受影响。</p>','<button data-action="close-modal">取消</button><button class="danger" data-action="skill-delete-confirm" data-id="'+E(id)+'">删除</button>');
}
function skillDimensionsModal(){
 const rows=skillAxes.map((axis,index)=>'<article data-axis-row="'+index+'"><div class="skill-mini"><label>名称<input type="text" data-axis-name value="'+E(axis.name)+'"></label><label>分类值（逗号分隔）<input type="text" data-axis-values value="'+E(axis.values.join('，'))+'"></label></div><div class="row" style="margin-top:6px"><span class="skill-badge">'+axis.values.length+' 个值</span><button class="small quiet danger" data-action="skill-axis-remove" data-index="'+index+'" '+(skillAxes.length<=1?'disabled':'')+'>删除这一维度</button></div></article>').join('');
 modal('管理 Skills 分类','<p class="pageintro" style="margin-bottom:12px">分类只影响 Skills 包的整理与筛选，和公共提示词库、项目里的分类互不影响。修改后原有内容会保留，删掉的值会从已有 skill 上移除。</p><div class="skill-pick">'+rows+'</div><div class="row" style="margin-top:10px"><button class="small" data-action="skill-axis-add">＋ 新增维度</button></div><div id="skillAxisError"></div>','<button data-action="close-modal">取消</button><button class="primary" data-action="skill-axis-save">保存分类</button>',true);
}
function readDimensionInputs(){
 return [...document.querySelectorAll('[data-axis-row]')].map(row=>({
  id:skillAxes[Number(row.dataset.axisRow)]?.id||('axis-'+Math.random().toString(36).slice(2,8)),
  name:row.querySelector('[data-axis-name]').value.trim(),
  values:row.querySelector('[data-axis-values]').value.split(/[,，\n]/).map(v=>v.trim()).filter(Boolean)}));
}
async function saveSkillDimensions(){
 const payload=readDimensionInputs();
 const result=await skillApi().skills_save_dimensions(payload);
 if(!result.ok){document.getElementById('skillAxisError').innerHTML='<p class="error">'+E(result.error)+'</p>';return}
 skillAxes=result.dimensions;
 await skillLoad(true);
 closeModal();render();toast('分类已更新');
}
async function deleteSkill(id){
 try{
  const result=await skillApi().skills_delete(id);
  if(!result.ok)throw Error(result.error);
  skillSelected.delete(id);closeModal();
  await skillLoad(true);
  if(state.skill===id)state.skill=null;
  render();toast('已删除 '+result.name);
 }catch(error){toast('删除失败：'+error.message)}
}
function closeSkillDetail(){
 if(state.skillFull){skillFullscreen(false);return}
 if(skillDirty){
  modal('还有未保存的修改','<p style="font-size:13px">“'+E(state.skillFile)+'”的编辑还没有保存。</p>','<button data-action="close-modal">继续编辑</button><button class="danger" data-action="skill-close-discard">放弃修改</button><button class="primary" data-action="skill-close-save">保存并返回</button>');
  return;
 }
 state.skill=null;state.skillFile=null;skillFileState=null;skillApplyFocus();render();
}

document.addEventListener('click',async ev=>{
 const button=ev.target.closest('[data-action]');
 if(!button)return;
 const action=button.dataset.action;
 if(!action.startsWith('skill-'))return;
 ev.preventDefault();ev.stopImmediatePropagation();
 try{
  if(action==='skill-import'||action==='skill-import-folder')await startSkillImport(action==='skill-import-folder'?'folder':'file');
  else if(action==='skill-import-confirm')await confirmSkillImport();
  else if(action==='skill-import-cancel'){await skillApi().skills_cancel(skillToken);skillToken=null;skillCandidates=[];closeModal()}
  else if(action==='skill-open'){state.skill=button.dataset.id;state.skillFile=null;state.skillFull=false;skillDirty=false;render()}
  else if(action==='skill-close')closeSkillDetail();
  else if(action==='skill-close-discard'){skillDirty=false;closeModal();state.skill=null;state.skillFile=null;render()}
  else if(action==='skill-close-save'){await saveSkillText();closeModal();if(!skillDirty){state.skill=null;state.skillFile=null;render()}}
  else if(action==='skill-file'){if(skillDirty){toast('先保存或放弃当前修改再切换文件');return}state.skillFile=button.dataset.path;render()}
  else if(action==='skill-view'){state.skillView=button.dataset.view;render()}
  else if(action==='skill-save')await saveSkillText();
  else if(action==='skill-meta')skillMetaModal(button.dataset.id);
  else if(action==='skill-meta-save')await saveSkillMeta(button.dataset.id);
  else if(action==='skill-full')skillFullscreen(!state.skillFull);
  else if(action==='skill-manage-dimensions')skillDimensionsModal();
  else if(action==='skill-axis-add'){
   const list=document.querySelector('.skill-pick');if(!list)return;
   const index=list.querySelectorAll('[data-axis-row]').length;
   const article=document.createElement('article');article.dataset.axisRow=String(index);
   article.innerHTML='<div class="skill-mini"><label>名称<input type="text" data-axis-name placeholder="例如：行业"></label><label>分类值（逗号分隔）<input type="text" data-axis-values placeholder="例如：教育，医疗"></label></div><div class="row" style="margin-top:6px"><span class="skill-badge">新维度</span><button class="small quiet danger" data-action="skill-axis-remove" data-index="'+index+'">移除</button></div>';
   list.append(article);
  }
  else if(action==='skill-axis-remove'){
   const row=button.closest('[data-axis-row]');
   if(row&&document.querySelectorAll('[data-axis-row]').length>1)row.remove();
  }
  else if(action==='skill-axis-save')await saveSkillDimensions();
  else if(action==='skill-clear-filters'){state.skillFilters={};render()}
  else if(action==='skill-delete')skillDeleteModal(button.dataset.id);
  else if(action==='skill-delete-confirm')await deleteSkill(button.dataset.id);
  else if(action==='skill-export')await exportSkills([button.dataset.id]);
  else if(action==='skill-export-selected')await exportSkills([...skillSelected]);
  else if(action==='skill-clear-selection'){skillSelected.clear();paintSkillList()}
 }catch(error){toast(error.message)}
},false);
document.addEventListener('click',ev=>{
 const box=ev.target.closest('[data-skill-select]');if(!box)return;
 box.checked?skillSelected.add(box.dataset.skillSelect):skillSelected.delete(box.dataset.skillSelect);
 paintSkillList();
},true);
document.addEventListener('input',ev=>{
 if(ev.target.id==='skillSearch'){state.skillQuery=ev.target.value;paintSkillList()}
 if(ev.target.dataset?.skillFilter){state.skillFilters={...(state.skillFilters||{}),[ev.target.dataset.skillFilter]:ev.target.value};paintSkillList()}
},true);
window.addEventListener('keydown',ev=>{
 if(state.page!=='skills'||!state.skill||document.querySelector('#modalRoot .modal'))return;
 if(ev.key==='Escape'){ev.preventDefault();closeSkillDetail();return}
 if(ev.key==='F11'){ev.preventDefault();ev.stopImmediatePropagation();skillFullscreen(!state.skillFull);return}
 if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='s'){ev.preventDefault();if(skillDirty)saveSkillText()}
},false);
/* Leaving through any shared navigation must not keep the hidden chrome. */
window.addEventListener('click',ev=>{
 if(!document.body.classList.contains('skill-focus'))return;
 const button=ev.target.closest('[data-action]');if(!button)return;
 if(['ui-back','back-workspace','ui-page'].includes(button.dataset.action)){state.skillFull=false;skillApplyFocus()}
},true);
window.skillAPI={refresh:()=>skillLoad(true),importFile:()=>startSkillImport('file'),importFolder:()=>startSkillImport('folder')};
