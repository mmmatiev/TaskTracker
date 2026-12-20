'use strict';
let selection=null
const closedBranches=new Set(), projectDrafts=new Map(), archivedProjects=new Set()
const editable=t=>active(t)&&t.personalStatus!=='cancelled'&&!t.done&&!t.agent&&t.kind!=='event'
const plannable=t=>active(t)&&!t.done&&t.personalStatus!=='cancelled'&&!(t.agent&&['rejected','refused','failed','cancelled','completed'].includes(t.stage))
const openChildren=id=>S.tasks.some(t=>active(t)&&!t.done&&t.parentId===id)
function toggleBranch(id){
 if(closedBranches.has(id))closedBranches.delete(id)
 else closedBranches.add(id)
 listRows()
}
function treeRows(group,done){
 if(done||page==='search'||page==='archive'||page==='trash')return group.map(t=>row(t)).join('')
 const ids=new Set(group.map(t=>t.id))
 function branch(t,depth){
  const children=group.filter(c=>c.parentId===t.id)
  return row(t,children.length,depth)+(closedBranches.has(t.id)?'':children.map(c=>branch(c,depth+1)).join(''))
 }
 return group.filter(t=>!ids.has(t.parentId)).map(t=>branch(t,0)).join('')
}
function revealDone(id){
 if(!document.getElementById('row-'+id))go('tasks')
 foldedDone.delete(doneKey());listRows()
 const target=document.getElementById('row-'+id)
 target?.scrollIntoView({block:'center'});target?.focus({preventScroll:true})
}
function selectRow(id,on){
 if(on)selection.add(id);else selection.delete(id)
 listRows()
}
function bulkBar(items){
 if(!selection)return ''
 const ids=new Set(items.filter(editable).map(t=>t.id))
 selection=new Set([...selection].filter(id=>ids.has(id)))
 return `<div class="bulk">Выбрано · ${selection.size}<button onclick="editMeta([...selection])" ${selection.size?'':'disabled'}>Изменить</button><button onclick="selection=null;listRows()">Отмена</button></div>`
}
function descendantsOf(t){
 const children=S.tasks.filter(child=>child.parentId===t.id)
 return children.flatMap(child=>[child,...descendantsOf(child)])
}
function moveTreePreview(t,destination){
 if(t.parentId&&findTask(t.parentId)?.project!==destination)return {error:'Подзадача остаётся в проекте родителя. Перенесите основную задачу.'}
 const tree=[t,...descendantsOf(t)]
 const blocked=tree.find(x=>x.agent&&!x.done&&!canAssign(x.agent,destination))
 if(blocked)return {error:'Перенос недоступен. Проверьте права исполнителя «'+blocked.agent+'» в новом проекте.'}
 const readers=agentNames().filter(name=>agentEnabled(name,destination)&&S.agents[name].rights.includes('read_task'))
 return {message:'Перенести задач · '+tree.length+' → '+(destination||'Входящие')+'? '+(readers.length?'Доступ к карточкам получат '+readers.join(', '):destination?'Доступ определяется правами проекта.':'Записи станут личными.')}
}
function editMeta(ids){
 const items=ids.map(findTask).filter(editable)
 if(!items.length)return
 const many=items.length>1, t=items[0]
 const el=modal(`<div class="dh"><h2>${many?'Изменить задачи · '+items.length:esc(t.title)}</h2>${closeBtn()}</div>
 ${many?items.map(x=>`<p>${esc(x.title)}</p>`).join(''):''}
 <form><label>Проект<select name="project">${opts([...(many?[[-1,'Без изменений']]:[]),['','Входящие'],...S.projects.map((p,i)=>[i+1,p])],many?-1:t.project?S.projects.indexOf(t.project)+1:'')}</select></label>
 <label>Приоритет<select name="priority">${opts([...(many?[[0,'Без изменений']]:[]),[1,'Срочно'],[2,'Высокий'],[3,'Обычный'],[4,'Низкий']],many?0:t.priority)}</select></label>
 <div class="df"><button class="primary">Применить</button></div></form>`)
 el.querySelector('form').onsubmit=e=>{
  e.preventDefault();if(!allowed())return
  const f=e.target.elements, i=+f.project.value, n=+f.priority.value
  const dest=S.projects[i-1]||''
  const moving=items.filter(x=>i>=0&&x.project!==dest)
  const roots=moving.filter(x=>!moving.some(p=>descendantsOf(p).includes(x)))
  const checks=roots.map(x=>moveTreePreview(x,dest))
  const blocked=checks.find(x=>x.error)
  if(blocked)return toast(blocked.error)
  const apply=()=>{
   if(!allowed())return
   const set=new Set([...items,...roots.flatMap(descendantsOf)])
   const prev=[...set].map(x=>[x,x.priority,x.project,x.section,recordTaskChange(x,'Изменены проект или приоритет')])
   for(const x of set){
    if(i>=0&&x.project!==dest){x.project=dest;x.section=''}
    if(n&&items.includes(x))x.priority=n
   }
   selection=null;closeModal();render()
   toast('Обновлено · '+set.size,()=>{if(allowed())prev.forEach(([x,n,p,section,undo])=>{x.priority=n;x.project=p;x.section=section;undo()})})
  }
  if(moving.length)return askAction(checks.map(x=>x.message).join(' '),'Переместить',apply)
  apply()
 }
}
function reorder(id,delta){
 if(!allowed())return
 const t=findTask(id), rows=$$('#rows .taskname').map(b=>findTask(b.id.slice(4))).filter(x=>editable(x)&&x.parentId===t.parentId)
 const other=rows[rows.indexOf(t)+delta]
 if(!other)return toast('Дальше переместить нельзя')
 const a=S.tasks.indexOf(t),b=S.tasks.indexOf(other)
 ;[S.tasks[a],S.tasks[b]]=[other,t];closeModal();listRows()
}
function optionsFor(id){
 const t=findTask(id)
 const choice=(name,action)=>`<button onclick="${action}">${name}</button>`
 const menu=[choice('Открыть',`openTask('${id}')`)]
 if(plannable(t))menu.push(choice(t.agent?'Моя проверка':'Назначить время',`showTime('${id}')`))
 if(t.time!=null&&plannable(t)&&t.kind!=='event')menu.push(choice('Снять время',`unschedule('${id}')`))
 if(editable(t)){
  menu.push(choice('Проект и приоритет',`editMeta(['${id}'])`),choice('Добавить подзадачу',`closedBranches.delete('${id}');quickAdd(findTask('${id}').day,null,30,'task','${id}')`))
  if(t.day&&t.day<TODAY)menu.push(choice('Перенести на сегодня без времени',`carryToday('${id}')`))
  if(!sortHigh&&['tasks','project','inbox'].includes(page))menu.push(choice('↑ Выше',`reorder('${id}',-1)`),choice('↓ Ниже',`reorder('${id}',1)`))
  menu.push(choice('Выбрать несколько',`selection=new Set(['${id}']);closeModal();listRows()`))
 }
 if(!t.agent||t.done)menu.push(choice('В архив',`moveAway('${id}',false)`),choice('В корзину',`moveAway('${id}',true)`))
 modal(`<div class="dh"><h2>${esc(t.title)}</h2>${closeBtn()}</div><div class="choices">${active(t)?menu.join(''):choice('Восстановить',`restore('${id}')`)}</div>`)
}
function carryToday(id){
 if(!allowed())return
 const t=findTask(id), old={day:t.day,time:t.time}
 t.day=TODAY;t.time=null;closeModal();render();toast('Перенесено на сегодня',()=>{if(allowed())Object.assign(t,old)})
}
// Project metadata lives for the lifetime of this demo tab.
const projectCards=new Map()
function projectCard(name){
 if(!projectCards.has(name))projectCards.set(name,{
  goal:'',description:'',due:'',completed:false,sections:[],
  revisions:[{text:'',sources:[],at:new Date(),author:'Владелец'}]
 })
 return projectCards.get(name)
}
window.projectSections=name=>name?[...projectCard(name).sections]:[]
window.projectRevision=name=>name?projectCard(name).revisions.length:null
const projectTasks=name=>S.tasks.filter(t=>active(t)&&t.kind!=='event'&&t.project===name)
function projectToolbar(){
 const p=projectCard(project),items=projectTasks(project),done=items.filter(t=>t.done).length
 return `<div id="projectToolbar" class="pr-line">
 <button onclick="newProject(project)" title="Карточка проекта">${p.completed?'Завершён':'Активен'}${p.due?' · до '+stamp(p.due):''}</button>
 <span>Готово ${done} из ${items.length}</span>
 <button onclick="projectContext(project)">Контекст · №${p.revisions.length}</button>
 <button onclick="manageSections()">Разделы · ${p.sections.length}</button></div>`
}
function projectRows(g){
 const names=projectSections(project)
 if(!names.length)return treeRows(g,false)
 return ['',...names].map((s,i)=>{
  const group=g.filter(t=>s?t.section===s:!names.includes(t.section))
  if(!s&&!group.length)return ''
  return `<div class="pr-section">${esc(s||'Без раздела')} · ${group.length}</div>`+treeRows(group,false)
 }).join('')
}
function projectMenu(){
 const completed=projectCard(project).completed
 modal(`<div class="dh"><h2>${esc(project)}</h2>${closeBtn()}</div><div class="choices">
 <button onclick="newProject(project)">Изменить проект</button>
 <button onclick="manageSections()">Управление разделами</button>
 <button onclick="projectContext(project)">Контекст и редакции</button>
 <button onclick="projectLifecycle(false)">${completed?'Открыть заново':'Завершить проект'}</button>
 <button onclick="projectLifecycle(true)">Архивировать проект</button></div>`)
}
function projectLifecycle(archive){
 const name=project,p=projectCard(name),open=projectTasks(name).filter(t=>!t.done)
 const action=archive?'Архивировать':p.completed?'Открыть заново':'Завершить'
 const el=modal(`<div class="dh"><h2>${action} проект «${esc(name)}»?</h2>${closeBtn()}</div>
 ${archive?'<p>Проект можно восстановить из архива. Задачи останутся в общих списках.</p>':''}
 <p>Открытых задач и поручений · ${open.length}. Их состояние сохранится.</p>
 <div class="choices">${open.map(t=>`<button onclick="openTask('${t.id}')">${esc(t.title)} · ${esc(t.agent||'Я')}</button>`).join('')}</div>
 <div class="df"><button class="secondary" onclick="projectMenu()">Назад</button><button class="primary">${action}</button></div>`)
 el.querySelector('.primary').onclick=()=>{
  if(!allowed())return
  if(archive){
   archivedProjects.add(name);p.position=S.projects.indexOf(name);S.projects.splice(p.position,1)
   go('archive')
  }else{p.completed=!p.completed;closeModal();render()}
 }
}
function restoreProject(i){
 if(!allowed())return
 const name=[...archivedProjects][i]
 if(!archivedProjects.delete(name))return
 S.projects.splice(projectCard(name).position,0,name)
 fold=false;go('project',S.projects.indexOf(name))
}
const prTooLarge=text=>new TextEncoder().encode(text).length>65536
function newProject(old=''){
 const p=old?projectCard(old):{},d=projectDrafts.get(old)||p
 const members=old?(window.agentNames?.()||[]).filter(n=>S.agents[n].projects?.includes(old)):[]
 const el=modal(`<div class="dh"><h2>${old?'Карточка проекта':'Новый проект'}</h2>${closeBtn()}</div>
 <form class="pr-form">
 <label>Название<input autofocus required maxlength="200" name="title" id="projectName" value="${esc(d.title??old)}"></label>
 <label>Цель<input name="goal" value="${esc(d.goal)}"></label>
 <label>Описание · Markdown<textarea name="description" rows="4">${esc(d.description)}</textarea></label>
 <label>Срок<input type="date" name="due" value="${esc(d.due)}"></label>
 <p>Участники · Владелец${members.map(n=>' · '+esc(n)+(agentEnabled(n,old)?'':' (нет доступа)')).join('')}</p>
 <div class="df"><button class="primary">${old?'Сохранить':'Создать'}</button></div></form>`)
 const form=el.querySelector('form')
 form.oninput=()=>projectDrafts.set(old,Object.fromEntries(new FormData(form)))
 form.onsubmit=e=>{
  e.preventDefault()
  const {title,goal,description,due}=Object.fromEntries(new FormData(form)),v=title.trim()
  if(!allowed())return
  if(!v)return toast('Введите название проекта')
  if([goal,description].some(prTooLarge))return toast('Лимит каждого поля — 64 КиБ')
  if(old!==v&&(S.projects.includes(v)||archivedProjects.has(v)))return toast('Такой проект уже есть')
  if(old&&old!==v){
   S.projects[S.projects.indexOf(old)]=v
   S.tasks.forEach(t=>{if(t.project===old)t.project=v;if(t.contextProject===old)t.contextProject=v})
   projectCards.delete(old);projectCards.set(v,p)
   window.renameAgentProject?.(old,v);window.renameSeriesProject?.(old,v)
   drafts.set('p:'+v,$('#rapid input')?.value||'');drafts.delete('p:'+old)
   if(foldedDone.delete('project:'+old))foldedDone.add('project:'+v)
  }else if(!old)S.projects.push(v)
  Object.assign(projectCard(v),{goal,description,due})
  projectDrafts.delete(old);fold=false;go('project',S.projects.indexOf(v))
 }
}
function manageSections(){
 const names=projectCard(project).sections
 const el=modal(`<div class="dh"><h2>Разделы проекта</h2>${closeBtn()}</div>
 <p>Разделы наследуют доступ проекта. Выбрать раздел можно в карточке задачи.</p>
 ${names.map((s,i)=>`<div class="pr-line"><strong>${esc(s)}</strong>
 <button aria-label="Выше" ${i?'':'disabled'} onclick="shiftSection(${i},-1)">↑</button>
 <button aria-label="Ниже" ${i<names.length-1?'':'disabled'} onclick="shiftSection(${i},1)">↓</button>
 <button onclick="editSection(${i})">Изменить</button>
 <button onclick="removeSection(${i})">В архив</button></div>`).join('')}
 <div class="df"><button class="primary" onclick="editSection()">Добавить раздел</button></div>`)
}
function shiftSection(i,d){
 const names=projectCard(project).sections
 if(!allowed()||!names[i+d])return
 names.splice(i+d,0,names.splice(i,1)[0]);render();manageSections()
}
function editSection(i){
 const names=projectCard(project).sections,old=names[i]
 const el=modal(`<div class="dh"><h2>${old?'Изменить раздел':'Новый раздел'}</h2>${closeBtn()}</div>
 <form class="pr-form"><label>Название<input autofocus required maxlength="200" value="${esc(old)}"></label>
 <div class="df"><button type="button" class="secondary" onclick="manageSections()">Назад</button><button class="primary">Сохранить</button></div></form>`)
 el.querySelector('form').onsubmit=e=>{
  e.preventDefault()
  const v=el.querySelector('input').value.trim()
  if(!allowed())return
  if(!v||v!==old&&names.includes(v))return toast('Введите уникальное название раздела')
  if(old){
   names[i]=v
   S.tasks.forEach(t=>{if(t.project===project&&t.section===old)t.section=v})
   window.renameSeriesSection?.(project,old,v)
  }else names.push(v)
  render();manageSections()
 }
}
function removeSection(i){
 const names=projectCard(project).sections,s=names[i]
 const affected=()=>S.tasks.filter(t=>t.project===project&&t.section===s)
 const items=affected(),deps=()=>window.sectionSeries?.(project,s)||[],blocked=deps()
 const reason=blocked.length?'Измените шаблон или остановите серии повторов · '+blocked.join(', '):items.length>100?'Сначала перенесите часть задач. Лимит за раз — 100.':''
 const el=modal(`<div class="dh"><h2>Архивировать раздел «${esc(s)}»?</h2>${closeBtn()}</div>
 <div class="pr-form">${reason?esc(reason):`<label>Куда перенести задачи · ${items.length}<select>${opts([['','Без раздела'],...names.filter(n=>n!==s).map(n=>[n,n])],'')}</select></label>`}
 <div class="df"><button class="secondary" onclick="manageSections()">Назад</button>${reason?'':'<button class="primary">Архивировать</button>'}</div></div>`)
 if(reason)return
 el.querySelector('.primary').onclick=()=>{
  if(!allowed())return
  const now=affected()
  if(deps().length||now.length!==items.length||items.some(t=>!now.includes(t)))return removeSection(i)
  items.forEach(t=>t.section=el.querySelector('select').value)
  names.splice(i,1);render();manageSections()
 }
}
function projectContext(name,version=projectRevision(name),readOnly=false){
 const p=projectCard(name),revision=p.revisions[version-1]
 if(!revision)return toast('Редакция недоступна')
 const latest=!readOnly&&version===p.revisions.length,d=latest&&p.draft||revision
 const el=modal(`<div class="dh"><h2>Контекст · ${esc(name)}</h2>${closeBtn()}</div>
 <form class="pr-form"><label>История редакций<select>${opts(p.revisions.map((r,i)=>[i+1,`№${i+1} · ${r.author} · ${r.at.toLocaleString('ru-RU')}`]).reverse(),version)}</select></label>
 <label>Инструкции владельца · Markdown<textarea rows="8" name="markdown" ${latest?'':'readonly'} placeholder="Цели, ограничения и принятые решения">${esc(d.text)}</textarea></label>
 <strong>Внешние источники</strong><p>Ссылки не меняют права и инструкции владельца.</p>
 <div class="pr-sources"></div>
 ${latest?'<button type="button" class="secondary">Добавить ссылку</button><div class="df"><button class="primary">Сохранить новую редакцию</button></div>':'<p>Историческая редакция доступна только для чтения.</p>'}
 </form>`)
 const form=el.querySelector('form'),sources=form.querySelector('.pr-sources')
 form.querySelector('select').onchange=e=>projectContext(name,+e.target.value,readOnly)
 function saveDraft(){
  p.draft={text:form.elements.markdown.value,sources:Array.from(sources.children,row=>({label:row.children[0].value.trim(),url:row.children[1].value.trim()}))}
 }
 function addSource({label='',url=''}={}){
  const row=document.createElement('div')
  row.className='pr-line'
  row.innerHTML=`<input aria-label="Подпись ссылки" placeholder="Подпись" value="${esc(label)}" ${latest?'':'readonly'}>
  <input aria-label="Адрес ссылки" type="url" required placeholder="https://" value="${esc(url)}" ${latest?'':'readonly'}>
  ${latest?'<button type="button">Убрать</button>':''}`
  if(latest)row.lastElementChild.onclick=()=>{row.remove();saveDraft()}
  sources.append(row)
 }
 d.sources.forEach(addSource)
 if(!latest)return
 form.oninput=e=>{if(e.target.tagName!=='SELECT')saveDraft()}
 form.querySelector('.secondary').onclick=()=>{addSource();sources.lastChild.firstChild.focus()}
 form.onsubmit=e=>{
  e.preventDefault();if(!allowed())return
  saveDraft()
  if(prTooLarge(p.draft.text))return toast('Лимит документа — 64 КиБ')
  if(p.draft.sources.some(s=>!/^https?:\/\//i.test(s.url)))return toast('Укажите ссылку HTTP или HTTPS')
  p.revisions.push({...p.draft,at:new Date(),author:'Владелец'})
  delete p.draft;closeModal();render();toast('Контекст сохранён · №'+p.revisions.length)
 }
}
