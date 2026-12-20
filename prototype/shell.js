'use strict';
const TODAY='2026-12-21', $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c])
const icon=(n,size=17)=>`<svg width="${size}" height="${size}" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[n]||glyphs.circle}</svg>`
const hm=n=>[Math.floor(n/60),n%60].map(t=>String(t).padStart(2,'0')).join(':'), mins=t=>Number(t.slice(0,2))*60+Number(t.slice(3))
const stamp=(d,full=false)=>d?new Date(d+'T12:00:00').toLocaleDateString('ru-RU',{...(full?{weekday:'short'}:{}),day:'numeric',month:full?'long':'short'}).replace('.',''):'Без даты'
const color=['#7664d9','#28988b','#de8850','#4d8acb','#c367a2','#83a144']
let seq=0
function task(title,project='',day='',time=null,duration=30,extra={}){return {id:'t'+(++seq),title,project,day,time,duration,priority:3,due:'',description:'',agent:'',stage:'',review:false,done:false,archived:false,deleted:false,criteria:'',question:'',sub:[],...extra}}
const S={demo:true,day:TODAY,offline:false,projects:['ВКР','Учёба','Личное','Axis Vector'],tasks:[
task('Подготовить обзор статей','ВКР',TODAY,600,30,{agent:'Мира',stage:'question',review:true,criteria:'Сравнить два подхода и дать ссылки на первоисточники.',question:'Включить в обзор статьи на английском?'}),
task('Сверить список источников','ВКР',TODAY,null,30,{agent:'Лев',stage:'review',criteria:'Указать дубли и номера записей.'}),
task('Отправить план доклада','Учёба',TODAY,null,30,{due:'2026-12-20',priority:1}),
task('Написать выводы к главе 2','ВКР',TODAY,null,60,{priority:2,sub:[{text:'Выделить главные результаты',done:true},{text:'Согласовать формулировки',done:false}]}),
task('Обсудить макеты календаря','Axis Vector',TODAY),
task('Записаться к стоматологу','Личное',TODAY),
task('Забрать заказ','Личное',TODAY),
task('Проверить даты конференции'), task('Разобрать заметки с семинара'),
task('Созвон с командой','Axis Vector',TODAY,540),task('Написать введение к ВКР','ВКР',TODAY,660,90),task('Семинар по архитектуре','Учёба',TODAY,840,60),task('Тренировка','Личное',TODAY,990,60),
task('Встреча с руководителем','ВКР','2026-12-22',690,60),task('Практикум','Учёба','2026-12-23',780,90),task('Проверка прототипа','Axis Vector','2026-12-24',660,60),
task('Разобрать почту','Личное',TODAY,null,30,{done:true}),task('Скачать методичку','Учёба','',null,30,{archived:true}),task('Черновик отчёта','Учёба','',null,30,{deleted:true})
]}
const findTask=id=>S.tasks.find(t=>t.id===id), active=t=>!t.deleted&&!t.archived
let page='today',project='',mode='both',ratio=48,menuSmall=false,collapsed=false,fold=false,query='',sortHigh=false,chosen='',scroll=0
const tiny=()=>innerWidth<=740, narrow=()=>innerWidth<=980
const sections={today:['sun','Сегодня'],inbox:['inbox','Входящие'],tasks:['list-todo','Все задачи'],calendar:['calendar-days','Календарь'],attention:['messages-square','Внимание'],agents:['bot','Агенты'],archive:['archive','Архив'],trash:['trash','Корзина'],settings:['settings','Настройки'],search:['search','Поиск'],project:['folder','Проект']}
const btn=(i,txt,fn,cl='ib')=>`<button class="${cl}" aria-label="${esc(txt)}" title="${esc(txt)}" onclick="${fn}">${icon(i)}</button>`
const closeBtn=()=>btn('x','Закрыть','abandon()')
function toast(text,undo,show){
 const s=$('#snack');(dlg.open?dlg:document.body).append(s);clearTimeout(toast.timer);s.hidden=false;s.replaceChildren(String(text))
 if(show){const a=document.createElement('button');a.textContent='Показать';a.onclick=()=>{s.hidden=true;show()};s.append(a)}
 if(typeof undo==='function'){const a=document.createElement('button');a.textContent='Отменить';a.onclick=()=>{s.hidden=true;undo();render()};s.append(a)}
 toast.timer=setTimeout(()=>s.hidden=true,undo?6500:3500)
}
let focusBack
const dlg=$('#dialog')
function askAction(message,action,accept){
 const d=document.createElement('dialog');d.className='prompt';d.setAttribute('aria-label',message)
 d.innerHTML='<h2>'+esc(message)+'</h2><div class="df"><button class="secondary">Отмена</button><button class="primary">'+esc(action)+'</button></div>'
 document.body.append(d);d.onclose=()=>d.remove()
 d.querySelector('.secondary').onclick=()=>d.close()
 d.querySelector('.primary').onclick=()=>{d.close();accept()}
 d.showModal()
}
function abandon(){
 if(dlg.querySelector('.ed-form')&&window.closeTaskEditor)return window.closeTaskEditor()
 if(dlg.open&&$('#projectName')&&projectDrafts.has(page==='project'?project:''))toast('Название сохранено до перезагрузки')
 closeModal()
}
function modal(html){
 if(!dlg.open)focusBack=document.activeElement
 const el=$('#inside');el.innerHTML=html;dlg.className='';dlg.scrollTop=0
 if(!dlg.open)dlg.showModal()
 const h=el.querySelector('h1,h2,h3')
 dlg.setAttribute('aria-label',h?.textContent||'Карточка задачи')
 ;(el.querySelector('[autofocus]')||el.querySelector('button,input,textarea'))?.focus({preventScroll:true})
 return el
}
function closeModal(){document.body.append($("#snack"));dlg.close();const ref=focusBack;requestAnimationFrame(()=>{if(!dlg.open)(ref?.isConnected?ref:document.getElementById(ref?.id)||$('#rapid input')||$('.railToggle')||$('#start'))?.focus({preventScroll:true})})}
dlg.oncancel=e=>{e.preventDefault();abandon()}
dlg.onclick=e=>{if(e.target===dlg){const r=dlg.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)abandon()}}
function railClass(){
 $('#frame').className=(narrow()?(menuSmall?'mobileOpen':'mini'):(collapsed?'mini':''))
 $('#main').inert=narrow()&&menuSmall
 $('#rail').inert=narrow()?!menuSmall:collapsed
}
function toggleNav(){if(narrow())menuSmall=!menuSmall;else collapsed=!collapsed;railClass();if($('#drag'))adjust(ratio);(menuSmall?$('#start'):$('.railToggle'))?.focus({preventScroll:true})}
function go(p,idx){
 if(window.ownerLocked)return
 if(p==='search'&&page!=='search')searchFilter={}
 if(catalogOpen)leaveCatalog()
 if($('#list'))$('#list').scrollTop=0
 if(dlg.open)closeModal()
 selection=null;menuSmall=false;page=p;scroll=0;query='';sortHigh=false
 if(p==='project')project=S.projects[idx]
 if(p==='today'){S.day=TODAY;mode='both';calendarWeek(false)}
 if(p==='calendar')calendarWeek(true)
 render();if(p==='search')$('#finder').focus()
}
function navhtml(){
 let counters={attention:attentionCount(),inbox:S.tasks.filter(t=>active(t)&&t.kind!=='event'&&!t.project&&!t.done).length}
 const nav=p=>`<button class="nav ${p===page?'on':''}" ${page===p&&!(p==='today'&&S.day!==TODAY)?'aria-current="page"':''} onclick="go('${p}')">${icon(sections[p][0],18)}${sections[p][1]}${p==='inbox'?`<span id="navInboxCount" class="num" ${counters[p]?'':'hidden'}>${counters[p]}</span>`:counters[p]?`<span class="num">${counters[p]}</span>`:p==='search'?'<kbd>/</kbd>':''}</button>`
 return `<div class="brand"><svg width="27" height="27" viewBox="0 0 32 32" fill="none" aria-hidden="true"><rect width="32" height="32" rx="9" fill="var(--accent)"/><path d="M5 23 14 7l5 8-3 5-2-4-4 7zM17 24l9-16h-5l-7 12z" fill="var(--on-accent)"/></svg>Axis Vector ${btn('sidebar','Свернуть меню','toggleNav()')}</div>
 <button class="new" id="start" onclick="quickAdd()">${icon('plus',19)}Добавить задачу<kbd>Q</kbd></button>
 ${document.body.hasAttribute('data-catalog')?'<button class="nav" onclick="showCatalog()">← К каталогу</button>':''}
 <nav>${['search','today','inbox','tasks','calendar','attention','agents'].map(nav).join('')}
 <div class="projhead"><button onclick="fold=!fold;render()" aria-expanded="${!fold}">${icon(fold?'chevron-right':'chevron-down',14)}Проекты</button>${btn('plus','Добавить проект','newProject()')}</div>
 ${fold?'':S.projects.map((p,i)=>`<button class="nav ${page==='project'&&project===p?'on':''}" onclick="go('project',${i})"><i class="dot" style="background:${color[i%6]}"></i>${esc(p)}</button>`).join('')}</nav>
 <div class="foot">${['archive','trash','settings'].map(nav).join('')}<div class="me"><b>М</b><div>Моё пространство<small>Демо · Владелец</small></div>${btn('rotate-ccw','Начать демо заново','resetDemo()')}</div></div>`
}
function effectiveMode(){return tiny()&&mode==='both'?'list':mode}
function switchMode(m){mode=m;render()}
function adjust(n){
 const work=$('#work'),w=work.clientWidth, min=Math.max(30,Math.ceil(31800/w))
 ratio=Math.max(min,Math.min(100-min,n));work.style.setProperty('--ratio',ratio+'%')
 $('#drag')?.setAttribute('aria-valuenow',Math.round(ratio))
}
function split(){
 const b=$('#drag');if(!b)return
 adjust(ratio)
 b.onpointerdown=e=>{b.setPointerCapture(e.pointerId)}
 b.onpointermove=e=>{if(b.hasPointerCapture(e.pointerId)){const box=$('#work').getBoundingClientRect();adjust((e.clientX-box.x)*100/box.width)}}
 b.onkeydown=e=>{if(['ArrowLeft','ArrowRight','Enter'].includes(e.key)){e.preventDefault();adjust(e.key==='Enter'?50:ratio+(e.key==='ArrowRight'?3:-3))}}
 b.ondblclick=()=>adjust(50)
}
const drafts=new Map()
function render(){
 if(window.ownerLocked)return
 if(catalogOpen){if(!$('#catalog'))renderCatalog();return}
 const oldInput=$('#rapid input')
 if(oldInput)drafts.set(oldInput.dataset.slot,oldInput.value)
 if($('#list'))scroll=$('#list').scrollTop
 const title=page==='project'?project:page==='today'&&S.day!==TODAY?stamp(S.day,true):sections[page][1]
 document.title=title+' — Axis Vector'
 $('#rail').innerHTML=navhtml();railClass()
 if(!dlg.open&&document.activeElement?.classList.contains('railToggle'))document.activeElement.blur()
 const today=page==='today',m=effectiveMode()
 $('#top').innerHTML=`${btn('sidebar','Показать меню','toggleNav()','ib railToggle')}<div class="heading"><h1>${esc(title)}</h1>${today&&S.day===TODAY?'<span>Пн, 21 декабря</span>':''}</div>
 ${page==='project'?btn('more','Управление проектом','projectMenu()'):''}<div class="tools">${today?`<div class="modes">${[['list','list','Список'],['both','columns','Вместе'],['calendar','calendar','Календарь']].filter(v=>!tiny()||v[0]!=='both').map(([key,i,n])=>`<button aria-label="${n}" title="${n}" aria-pressed="${key===m}" onclick="switchMode('${key}')">${icon(i,16)}<span>${n}</span></button>`).join('')}</div>`:''}
 ${btn('plus','Новая задача','quickAdd()','ib fast')}${appearanceButton()}${btn('keyboard','Горячие клавиши','keysHelp()','ib keytip')}${btn(S.offline?'wifi-off':'wifi',S.offline?'Восстановить связь':'Демо · Отключить связь','toggleOffline()')}</div>`
 connectionBar()
 const w=$('#work')
 w.className=today&&m==='both'?'split':''
 const cal='<div id="cal"></div>'
 if(['settings','agents','attention'].includes(page)){
 w.innerHTML='<div class="content"><div id="full"></div></div>'
 if(page==='settings')settings()
 else if(page==='agents')renderAgents($('#full'));else renderAttention($('#full'),false)
 }else if(page==='calendar'||today&&m==='calendar'){
 w.innerHTML=cal;renderCalendar($('#cal'))
 }else{
 w.innerHTML=`<section id="tasksPanel">${page==='project'?window.projectToolbar?.()||'':''}${page==='search'?`<input type="search" id="finder" value="${esc(query)}" placeholder="Поиск по названию и описанию" aria-label="Поиск" oninput="query=this.value;listRows()">${filterControls()}`:page==='trash'||page==='archive'?'':`<form id="rapid" onsubmit="rapid(event)">${btn('plus','Добавить','void 0','ib addInline')}<input required maxlength="160" placeholder="${today?'Добавить на '+(S.day===TODAY?'сегодня':stamp(S.day)):'Добавить задачу'}" aria-label="Быстрая запись" autocomplete="off"/><kbd>Enter</kbd></form>`}
 <div id="list">${today?'<div id="attention"></div>':''}<div id="rows"></div></div></section>${today&&m==='both'?`<button id="drag" role="separator" aria-orientation="vertical" aria-label="Ширина списка" title="Изменить ширину панелей"></button>${cal}`:''}`
 if(today&&m==='list'){
 $('#tasksPanel').insertAdjacentHTML('afterbegin',`<div class="daynav">${btn('chevron-left','Предыдущий день','shiftDay(-1)')}<input type="date" aria-label="День списка" value="${S.day}" onchange="if(this.value)selectCalendarDay(this.value)">${btn('chevron-right','Следующий день','shiftDay(1)')}<button onclick="selectCalendarDay(TODAY)">Сегодня</button></div>`)
 }
 if($('#rapid input')){
 const field=$('#rapid input');field.dataset.slot=page==='project'?'p:'+project:today?'d:'+S.day:page
 field.value=drafts.get(field.dataset.slot)||''
 }
 if(today&&S.day===TODAY)renderAttention($('#attention'),true)
 listRows();$('#list').scrollTop=scroll
 if($('#cal')){split();renderCalendar($('#cal'))}
 }
}
let rangeKey=[tiny(),narrow()].join()
window.addEventListener('resize',()=>{let k=[tiny(),narrow()].join();if(k!==rangeKey){rangeKey=k;menuSmall=false;render()}else if($('#drag'))adjust(ratio)})
const foldedDone=new Set()
const doneKey=()=>page==='project'?'project:'+project:page
function toggleDone(){
 const key=doneKey()
 if(foldedDone.has(key))foldedDone.delete(key)
 else foldedDone.add(key)
 listRows()
 $('#toggleDone')?.focus({preventScroll:true})
}
function shiftDay(n){const d=new Date(S.day+'T12:00Z');d.setUTCDate(d.getUTCDate()+n);selectCalendarDay(d.toISOString().slice(0,10))}
function listRows(){
 if(page==='project'&&$('#projectToolbar'))$('#projectToolbar').outerHTML=window.projectToolbar()
 const showDone=!foldedDone.has(doneKey())
 const today=page==='today'
 const late=t=>!!t.due&&t.due<TODAY&&S.day===TODAY
 const carry=t=>S.day===TODAY&&t.day&&t.day<TODAY&&!late(t)
 const recent=page==='search'&&!query.trim()&&!Object.values(searchFilter).some(Boolean)
 let items=S.tasks.filter(t=>page==='trash'?t.deleted:page==='archive'?t.archived&&!t.deleted:active(t)&&t.kind!=='event'&&(
 today?(!t.agent&&t.personalStatus!=='cancelled'&&(t.done?(t.doneDay||t.day)===S.day:late(t)||carry(t)||t.day===S.day&&(t.time==null||effectiveMode()==='list'))):
 page==='inbox'?!t.project:page==='project'?t.project===project:page==='search'?recent?t.seen:matchesFilter(t)&&(t.title+' '+t.description+' '+t.project).toLowerCase().includes(query.trim().toLowerCase()):true))
 if(recent)items.sort((a,b)=>b.seen-a.seen).splice(8)
 else if(sortHigh)items.sort((a,b)=>a.priority-b.priority)
 const label=t=>t.done?'Выполнено':!today?recent?'Недавние':'Задачи':late(t)?'Просрочено':carry(t)?'С прошлых дней':t.time!=null?'По времени':'Без времени'
 let groups=today?['Просрочено','Без времени','По времени','С прошлых дней','Выполнено']:[recent?'Недавние':'Задачи','Выполнено']
 let arr=groups.map(name=>items.filter(t=>label(t)===name))
 let out=page==='archive'?[...archivedProjects].map((p,i)=>`<button class="nav" onclick="restoreProject(${i})">Восстановить проект · ${esc(p)}</button>`).join(''):'',sorting=true
 arr.forEach((g,i)=>{
 if(!g.length)return
 const done=groups[i]==='Выполнено'
 if(done)g.sort((a,b)=>(b.doneOrder||0)-(a.doneOrder||0))
 out+=`<div class="group ${groups[i]==='Просрочено'?'late':''}">${done?`<button id="toggleDone" onclick="toggleDone()" aria-expanded="${showDone}" aria-controls="doneRows">${icon(showDone?'chevron-down':'chevron-right',16)}Выполнено <span>${g.length}</span></button>`:`${groups[i]} <span>${g.length}</span>`}${sorting&&!done?btn('arrow-down-up',sortHigh?'По порядку добавления':'Сначала важные','sortHigh=!sortHigh;listRows()','ib sorter'+(sortHigh?' sorted':'')):''}</div>`
 sorting=false
 if(groups[i]==='По времени')g.sort((a,b)=>a.time-b.time)
 const rows=page==='project'&&!done&&window.projectRows?projectRows(g):treeRows(g,done)
 out+=done?`<div id="doneRows" ${showDone?'':'hidden'}>${rows}</div>`:rows
 })
 $('#rows').innerHTML=bulkBar(items)+(out||`<div class="empty">${icon(page==='search'?'search':'check-check',32)}<strong>${page==='search'?'Ничего не найдено':'Здесь пока пусто'}</strong>${today?'Добавь дело выше или выбери время в календаре.':recent?'Введи название или открой задачу из списка.':''}</div>`)
}
function row(t,children=0,depth=0){
 const id=t.id, c=color[S.projects.indexOf(t.project)%6]||'#8592aa'
 const detail=[t.project||'Входящие',!t.done&&['','Срочно','Высокий','','Низкий'][t.priority],t.agent&&t.agent+' · '+agentStatus(t),!t.agent&&!t.done&&t.personalStatus&&t.personalStatus!=='planned'&&window.personalLabel?.(t),t.section&&page!=='project'&&t.section,t.rule&&'Повтор',t.sub?.length&&t.sub.filter(x=>x.done).length+'/'+t.sub.length,!t.done&&t.due&&'Срок '+(t.due==='2026-12-20'?'вчера':stamp(t.due)),t.day&&(page!=='today'||t.day!==S.day)&&stamp(t.day),t.parentId&&!depth&&'↳ '+findTask(t.parentId)?.title].filter(Boolean)
 return `<div class="taskline ${t.done?'done':''}" style="padding-left:${Math.min(depth,3)*16}px" oncontextmenu="event.preventDefault();optionsFor('${id}')" draggable="${!selection&&!t.agent&&plannable(t)&&t.personalStatus!=='cancelled'}" ondragstart="event.dataTransfer.setData('text/plain','${id}')">
 ${selection&&editable(t)?`<input type="checkbox" aria-label="Выбрать · ${esc(t.title)}" onchange="selectRow('${id}',this.checked)" ${selection.has(id)?'checked':''}>`:!active(t)?btn('rotate-ccw','Восстановить',`restore('${id}')`):t.personalStatus==='cancelled'&&!t.agent?btn('edit','Открыть отменённую задачу',`openTask('${id}')`):t.agent?btn('bot','Открыть поручение',`openTask('${id}')`):`<button id="tick-${id}" class="tick p${t.priority}" aria-label="${t.done?'Открыть заново':'Завершить'} · ${esc(t.title)}" onclick="completeTask('${id}')"><i>${t.done?icon('check',13):''}</i></button>`}
 ${children?`<button class="branch" aria-expanded="${!closedBranches.has(id)}" onclick="toggleBranch('${id}')">${icon(closedBranches.has(id)?'chevron-right':'chevron-down',14)}${children}</button>`:''}
 <button id="row-${id}" class="taskname" onclick="openTask('${id}')"><b>${esc(t.title)}</b><small><i class="dot" style="background:${c}"></i>${detail.map(v=>`<span class="${String(v).startsWith('Срок')&&t.due<TODAY?'late':''}">${esc(v)}</span>`).join('')}</small></button>
 ${plannable(t)&&t.personalStatus!=='cancelled'?`<button id="time-${id}" class="when" title="${t.agent?'Моя проверка':'Назначить время'}" aria-label="${t.agent?'Моя проверка':'Назначить время'} · ${esc(t.title)}" onclick="showTime('${id}')">${t.time==null?icon('clock',16):hm(t.time)}</button>`:''}
 ${btn('more','Действия с задачей',`optionsFor('${id}')`)}</div>`
}
function allowed(){if(window.ownerLocked)return false;if(S.offline){toast('Нет связи. Изменения не сохранены.');return false}return true}
let doneOrder=0, finishTimer
function completeTask(id,confirmed=false,source){
 if(!allowed())return
 const t=findTask(id)
 const tick=source||document.getElementById('tick-'+id)
 if(!t||!active(t)||t.kind==='event'||t.personalStatus==='cancelled'||t.agent||tick?.closest('.checking'))return
 if(!confirmed&&!t.done&&(t.sub.some(x=>!x.done)||openChildren(id)))return askAction('Остались открытые подзадачи или пункты. Завершить только основную задачу?','Завершить',()=>completeTask(id,true,source))
 const previous={done:t.done,doneDay:t.doneDay,doneOrder:t.doneOrder}
 t.done=!t.done
 t.doneDay=t.done?(page==='today'?S.day:TODAY):null
 t.doneOrder=t.done?++doneOrder:0
 const undoSeries=window.onPersonalDone?.(t)
 const line=tick?.closest('.taskline')||tick?.parentElement
 const animate=t.done&&line&&!matchMedia('(prefers-reduced-motion: reduce)').matches
 function finish(){
  if(!line?.isConnected||!line.matches('.taskline')){render();notify();return}
  const focused=document.activeElement
  const before=$$('#rows .taskname')
  const index=before.findIndex(n=>line.contains(n))
  const next=before[index+1]||before[index-1]
  const moveFocus=line.contains(focused)
  const rows=$('#rows')
  const positions=new Map(before.map(n=>[n.id,n.getBoundingClientRect().top]))
  listRows()
  if($('#cal')&&t.time!=null)renderCalendar($('#cal'))
  if(moveFocus){
   const target=next&&document.getElementById(next.id)
   const button=target?.closest('.taskline').querySelector('.tick')||target||$('#toggleDone')||document.getElementById('tick-'+id)
   button?.focus({preventScroll:true})
  }else if(focused.id&&!focused.isConnected)document.getElementById(focused.id)?.focus({preventScroll:true})
  if(animate){
   for(const name of rows.querySelectorAll('.taskname')){
    const delta=positions.get(name.id)-name.getBoundingClientRect().top
    const moved=name.closest('.taskline')
    if(name.id==='row-'+id)moved.animate([{opacity:.4,transform:'translateY(-5px)'},{opacity:1,transform:'none'}],{duration:200,easing:'ease-out'})
    else if(delta)moved.animate([{transform:'translateY('+delta+'px)'},{transform:'none'}],{duration:190,easing:'ease-out'})
   }
  }
  notify()
 }
 function notify(){
  toast(t.done?'Задача выполнена':'Задача снова открыта',()=>{if(allowed()){if(typeof undoSeries==='function')undoSeries();Object.assign(t,previous)}},t.done?()=>revealDone(id):null)
 }
 if(animate){
  line.classList.add('checking')
  line.draggable=false
  if(tick.querySelector('i'))tick.querySelector('i').innerHTML=icon('check',13)
  tick.setAttribute('aria-disabled','true')
 }
 // Keep the underlying state current even when navigation interrupts the effect.
 const inbox=$('#navInboxCount')
 if(inbox){const count=S.tasks.filter(x=>active(x)&&x.kind!=='event'&&!x.project&&!x.done).length;inbox.textContent=count;inbox.hidden=!count}
 // Let the last check finish before rearranging several rapidly checked rows.
 clearTimeout(finishTimer)
 if(animate)finishTimer=setTimeout(finish,parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--complete')))
 else finish()
}
function restore(id){
 if(!allowed())return
 let t=findTask(id);if(archivedProjects.has(t.project))return toast('Сначала восстановите проект из архива');t.deleted=t.archived=false;if(t.kind!=='event')t.time=null;t.review=false;closeModal();render();toast(t.kind==='event'?'Событие восстановлено':'Восстановлено без назначения времени')
}
function moveAway(id,del){
 const t=findTask(id)
 if(!allowed())return
 if(t.agent&&!t.done&&!['cancelled','failed','refused','rejected'].includes(t.stage)){toast('Сначала завершите поручение');return}
 const undoTrail=window.recordTaskChange?.(t,del?'В корзину':'В архив');let orig={...t};t[del?'deleted':'archived']=true;closeModal();render();toast(del?'Перемещено в корзину':'В архиве',()=>{if(allowed()){Object.assign(t,orig);undoTrail?.()}})
}
function openTask(id){let t=findTask(id);if(!t)return;t.seen=Date.now();if(!active(t))optionsFor(id);else if(t.agent)openAssignment(id);else editTask(id)}
function rapid(e){
 e.preventDefault();if(!allowed())return
 const input=$('#rapid input');if(!input.value.trim())return
 S.tasks.unshift(task(input.value.trim(),page==='project'?project:'',page==='today'?S.day:''));recordTaskChange(S.tasks[0],'Задача создана');input.value="";scroll=0;render();$('#list').scrollTop=0;$('#rapid input').focus();toast('Задача добавлена')
}
function unschedule(id){
 if(!allowed())return
 const t=findTask(id);if(!plannable(t)||t.kind==='event')return;const o={time:t.time,review:t.review,proposal:t.proposal,rebind:t.rebind}
 const {stage,attempt,version,agent,day}=t;delete t.proposal
 const undoTrail=window.recordTaskChange?.(t,'Время освобождено');t.time=null;t.review=false;t.rebind=false;closeModal();render();toast('Время освобождено',()=>{
 if(!allowed())return
 if(!active(t)||t.time!=null||t.day!==day||t.done||t.stage!==stage||attempt!==t.attempt||version!==t.version||agent!==t.agent)return toast('Задача изменилась. Отмена недоступна.')
 Object.assign(t,o);undoTrail?.()
 })
}

const opts=(arr,v)=>arr.map(([k,label])=>`<option value="${esc(k)}" ${k==v?'selected':''}>${esc(label)}</option>`).join('')
const timeDrafts=new Map()
function showTime(id){
 const t=findTask(id)
 if(t.personalStatus==='cancelled'||!plannable(t))return toast('Планирование недоступно')
 let el=modal(`<div class="dh"><h2>${t.agent?'Моя проверка':'Назначить время'}</h2>${closeBtn()}</div><p>${esc(t.title)}</p>
 <form><div class="fields"><label>День<input type="date" id="td" value="${t.time==null&&t.day<TODAY?(page==='today'?S.day:TODAY):t.day||S.day}" required></label><label>Начало<input autofocus type="time" id="tt" value="${t.time==null?'':hm(t.time)}" required></label><label>Длительность<select id="tl">${opts([...new Set([15,30,45,60,90,120,180,t.duration])].sort((a,b)=>a-b).map(n=>[n,n+' мин']),t.duration)}</select></label></div>
 <div id="times"></div><div class="df">${t.time==null||t.kind==='event'?'':`<button type="button" class="secondary" onclick="unschedule('${id}')">Снять время</button>`}<button class="primary">Запланировать</button></div></form>`)
 const slots=()=>{
 const span=+$('#tl').value
 let free=[]
 const day=$('#td').value
 for(const [start,end] of workRanges(day)){
  for(let i=day<TODAY?1440:day===TODAY?Math.max(start,Math.ceil(nowMinutes()/30)*30):start;i+span<=end;i+=30)
   if(!S.tasks.some(x=>x.id!==t.id&&active(x)&&x.day===day&&x.time!=null&&(!x.agent||x.review)&&x.time<i+span&&x.time+x.duration>i))free.push(hm(i))
 }
 if(t.time==null)$('#tt').value=free[0]||''
 $('#times').innerHTML=`<p>${free.length?'Свободное время':'В рабочие часы свободных окон не осталось. Выберите другой день или введите время вручную.'}</p><div class="chips">${free.map(h=>`<button type="button" onclick="document.getElementById('tt').value='${h}';this.form.onchange();document.getElementById('tt').focus()">${h}</button>`).join('')}</div>`
 }
 $('#tl').onchange=$('#td').onchange=slots;slots()
 const key=[id,t.agent,t.stage,t.day,t.time,t.duration].join('|')
 const draft=timeDrafts.get(key)
 if(draft){$('#td').value=draft.day;$('#tl').value=draft.span;slots();$('#tt').value=draft.time;toast('Восстановлен черновик времени')}
 el.querySelector('form').onchange=()=>timeDrafts.set(key,{day:$('#td').value,time:$('#tt').value,span:$('#tl').value})
 el.querySelector('form').onsubmit=e=>{e.preventDefault();if(allowed()&&scheduleTask(id,$('#td').value,mins($('#tt').value),+$('#tl').value)){timeDrafts.delete(key);closeModal()}}
}
function resetDemo(){askAction('Вернуть исходный пример? Изменения этого сеанса будут потеряны.','Начать заново',()=>location.reload())}
function keysHelp(){modal(`<div class="dh"><h2>Быстрые действия</h2>${closeBtn()}</div>${[['Q','Новая задача'],['/','Поиск'],['Пробел','Открыть задачу в фокусе'],['Esc','Вернуться к списку'],['← →','Изменить ширину на разделителе']].map(([k,l])=>`<p class="keyrow">${l}<kbd>${k}</kbd></p>`).join('')}`)}
document.addEventListener('keydown',e=>{
 if(window.ownerLocked||document.querySelector('dialog.prompt[open]'))return
 if(e.key==='Escape'&&!dlg.open&&menuSmall){toggleNav();return}
 if(e.key==='Escape'&&dlg.open){e.preventDefault();abandon();return}
 if(e.code==='Space'&&dlg.open&&focusBack?.classList.contains('taskname')&&e.target.matches('button.ib[aria-label="Закрыть"]')){e.preventDefault();abandon();return}
 if(dlg.open||e.ctrlKey||e.altKey||e.metaKey||e.target.matches('input,textarea,select'))return
 if(e.code==='Space'&&e.target.matches('#rows .taskname')){e.preventDefault();openTask(e.target.id.slice(4));dlg.querySelector('button.ib[aria-label="Закрыть"],.ag-icon')?.focus();return}
 if(catalogOpen)return
 if(e.code==='KeyQ'){e.preventDefault();if(menuSmall)toggleNav();quickAdd()}
 if(e.code==='Slash'){e.preventDefault();go('search')}
})

