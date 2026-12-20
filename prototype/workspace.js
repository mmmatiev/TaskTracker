'use strict';
// A single local demo session. No requests, persistent credentials or server authentication.
window.ownerLocked=false
const zones=[['Europe/Moscow','Москва',180],['UTC','UTC',0],['Europe/Kaliningrad','Калининград',120],['Asia/Yekaterinburg','Екатеринбург',300],['Asia/Novosibirsk','Новосибирск',420],['Asia/Vladivostok','Владивосток',600]]
const weekNames=['Пн','Вт','Ср','Чт','Пт','Сб','Вс']
const preferences={timezone:'Europe/Moscow',weekStart:1,start:540,end:1080,days:[1,2,3,4,5]}
const offsetFor=z=>zones.find(zone=>zone[0]===z)[2]
const zoneDelta=()=>offsetFor(preferences.timezone)-180
const nowMinutes=()=>564+zoneDelta()
window.ownerClock=()=>hm(nowMinutes())
function workRanges(day){
 if(!day||!preferences.days.includes(new Date(day+'T12:00Z').getUTCDay()||7))return []
 return [[preferences.start,preferences.end]]
}
function workLabel(day){return workRanges(day).length?hm(preferences.start)+'–'+hm(preferences.end):'Нерабочий день'}
let searchFilter={}
function filterControls(){
 const control=(name,label,values)=>`<label>${label}<select name="${name}" onchange="searchFilter[this.name]=this.value;listRows()">${opts([['','Все'],...values],searchFilter[name]||'')}</select></label>`
 const strings=a=>a.map(v=>[v,v])
 return `<details id="filterBox" ${Object.values(searchFilter).some(Boolean)?'open':''}><summary>Фильтры</summary><div class="ws-grid">
 ${control('project','Проект',[[':inbox','Входящие'],...strings(S.projects)])}
 ${control('assignee','Исполнитель',[[':owner','Я'],...strings(agentNames())])}
 ${control('status','Состояние',[['open','Открытые'],['planned','Запланирована'],['working','В работе'],['paused','На паузе'],['blocked','Заблокирована'],['review','На проверке'],['done','Выполнена'],['cancelled','Отменена']])}
 ${control('due','Дедлайн',[['late','Просрочено'],['today','Сегодня'],['future','Позже'],['none','Без срока']])}</div>
 <button class="av-link" onclick="searchFilter={};render();document.getElementById('finder').focus()">Сбросить фильтры</button></details>`
}
function matchesFilter(t){
 const f=searchFilter
 const state=t.done?'done':!t.agent?t.personalStatus||'planned':({question:'blocked',waiting:'paused',revision:'paused',review:'review',working:'working',cancelled:'cancelled',refused:'blocked',rejected:'blocked'})[t.stage]||'planned'
 const deadline=!t.due?'none':t.due<TODAY?'late':t.due===TODAY?'today':'future'
 return (!f.project||f.project===(t.project||':inbox'))&&(!f.assignee||f.assignee===(t.agent||':owner'))&&
 (!f.status||(f.status==='open'?!['done','cancelled'].includes(state):f.status===state))&&
 (!f.due||f.due===deadline&&(deadline!=='late'||!['done','cancelled'].includes(state)))
}
function settings(){
 const p=preferences
 $('#full').innerHTML=`<div class="param ws-panel"><h2>Рабочее пространство</h2>
 <p>Владелец · Демо · 21 декабря 2026 г. · ${ownerClock()}</p>
 <form id="scheduleSettings"><h3>Расписание</h3><div class="ws-grid">
 <label>Часовой пояс<select name="timezone">${opts(zones.map(([v,label])=>[v,label]),p.timezone)}</select></label>
 <label>Начало недели<select name="weekStart">${opts(weekNames.map((day,i)=>[i+1,day]),p.weekStart)}</select></label>
 <label>Начало дня<input name="start" type="time" required value="${hm(p.start)}"></label>
 <label>Конец дня<input name="end" type="time" required value="${hm(p.end)}"></label></div>
 <fieldset><legend>Рабочие дни</legend>${weekNames.map((day,i)=>`<label><input type="checkbox" name="weekday" value="${i+1}" ${p.days.includes(i+1)?'checked':''}> ${day}</label>`).join('')}</fieldset>
 <p role="alert" class="late" id="scheduleError"></p><button class="primary">Сохранить расписание</button></form>
 <h3>Отображение</h3>${appearanceSettings()}
 <label>Ширина списка на компьютере<select id="splitSelect">${opts([...new Set([40,48,50,60,ratio])].sort((a,b)=>a-b).map(n=>[n,Math.round(n)+' %']),ratio)}</select></label>
 <div class="choices"><button onclick="keysHelp()">${icon('keyboard')}Быстрые действия</button><button onclick="go('agents')">${icon('bot')}Управление агентами</button></div>
 <h3>Владелец</h3><div class="choices"><button onclick="changeDemoPassword()">Сменить демопароль</button><button onclick="lockOwner()">Выйти из демосеанса</button></div>
 <details><summary>Проверка прототипа</summary><p>Все изменения живут в текущей вкладке до перезагрузки. Внешние агенты и сервер не подключены.</p>
 <label><input type="checkbox" onchange="S.demo=this.checked" ${S.demo?'checked':''}> Действия от лица агентов</label>
 <div class="choices"><button onclick="toggleOffline()">${icon('wifi')}${S.offline?'Восстановить связь':'Имитировать потерю связи'}</button>
 <button onclick="lockOwner('Срок демосеанса истёк')">Завершить сеанс по тайм-ауту</button>
 <button onclick="resetDemo()">${icon('rotate-ccw')}Сбросить демо</button></div></details></div>`
 $('#splitSelect').onchange=e=>{ratio=+e.target.value;toast('Применится в разделе «Сегодня»')}
 $('#scheduleSettings').onsubmit=e=>{
  e.preventDefault();if(!allowed())return
  const form=new FormData(e.target),start=mins(form.get('start')),end=mins(form.get('end')),days=form.getAll('weekday').map(Number)
  const timezone=form.get('timezone'),delta=offsetFor(timezone)-offsetFor(p.timezone)
  const fail=text=>$('#scheduleError').textContent=text
  if(!days.length||start>=end)return fail('Выберите рабочие дни и укажите конец дня позже начала.')
  const planned=S.tasks.filter(t=>t.time!=null)
  if(delta&&planned.some(t=>t.time+delta<0||t.time+delta+t.duration>1440||t.proposal&&(t.proposal.to+delta<0||t.proposal.to+delta+t.duration>1440)))return fail('В этом поясе интервал пересечёт полночь. В демо доступны интервалы внутри одного дня. Пояс сохранён прежним.')
  if(delta){
   for(const t of planned){
    t.time+=delta
    if(t.proposal){t.proposal.from+=delta;t.proposal.to+=delta}
   }
   for(const t of S.tasks)if(t.decisionDue)t.decisionDue=hm((mins(t.decisionDue)+delta+1440)%1440)
   timeDrafts.clear()
  }
  Object.assign(p,{start,end,days,timezone,weekStart:+form.get('weekStart')})
  settings();toast('Расписание обновлено')
 }
}
let demoPass='demo'
function startWorkspace(){
 if(designParams.get('login')==='1'&&!catalogOpen)return lockOwner()
 render()
}
function lockOwner(message='Вход владельца'){
 if(dlg.open)closeModal()
 clearTimeout(toast.timer);$('#snack').hidden=true
 window.ownerLocked=true;$('#frame').hidden=true
 document.title='Вход · Axis Vector'
 const el=document.createElement('main');el.id='ownerLogin'
 el.innerHTML=`<form class="ws-login" autocomplete="off"><strong>Axis Vector</strong><h1>${esc(message)}</h1>
 <p>Демонстрация входа. Используйте только тестовые данные.</p>
 <label>Логин<input required name="login" autocomplete="off" placeholder="owner"></label>
 <label>Пароль<input required name="password" type="password" autocomplete="off"></label>
 <p class="late" role="alert"></p><button class="primary">Войти</button>
 <details><summary>Как войти в демо</summary><p>Логин owner, ${demoPass==='demo'?'пароль demo':'пароль изменён в этом сеансе'}. Перезагрузка сбрасывает пароль и данные.</p>
 <p>В рабочей версии доступ восстанавливает администратор сервера. После сброса пароля нужно войти повторно.</p></details></form>`
 document.body.append(el);el.querySelector('input').focus()
 el.querySelector('form').onsubmit=e=>{
  e.preventDefault();const f=e.target.elements
  if(f.login.value!=='owner'||f.password.value!==demoPass){f.password.value='';el.querySelector('[role=alert]').textContent='Неверный логин или пароль';return}
  el.remove();window.ownerLocked=false;$('#frame').hidden=false;go('today');window.openTaskHash?.()
 }
}
function changeDemoPassword(){
 const box=modal(`<div class="dh"><h2>Смена демопароля</h2>${closeBtn()}</div><form class="ws-login"><p>Только для этой вкладки. Не вводите настоящий пароль. Начальный демопароль — demo.</p>
 <label>Текущий пароль<input name="old" type="password" required autocomplete="off"></label>
 <label>Новый тестовый пароль<input name="next" type="password" required minlength="4" autocomplete="off"></label>
 <p role="alert" class="late"></p><button class="primary">Сменить и выйти</button></form>`)
 box.querySelector('form').onsubmit=e=>{
  e.preventDefault();if(!allowed())return
  const f=e.target.elements
  if(f.old.value!==demoPass||f.next.value===demoPass){box.querySelector('[role=alert]').textContent='Проверьте текущий пароль и укажите новый';return}
  demoPass=f.next.value;lockOwner('Пароль изменён. Войдите снова')
 }
}
function connectionBar(){
 const bar=$('#lost');bar.hidden=!S.offline
 bar.innerHTML=`Нет связи · Последнее обновление ${ownerClock()}. Изменения не подтверждены. <button onclick="toggleOffline()">Подключиться</button>${S.demo?' <button onclick="toggleOffline(true)">Демо · Получить новую сдачу при подключении</button>':''}`
}
let reconnecting=false
function toggleOffline(withResult=false){
 if(reconnecting)return
 if(!S.offline){S.offline=true;render();return}
 reconnecting=true
 const bar=$('#lost');bar.innerHTML='<span role="status">Обновляем задачи и решения…</span>'
 setTimeout(()=>{
  reconnecting=false;S.offline=false
  const id=withResult?window.simulateRemoteResult?.():''
  render()
  if(window.ownerLocked)return
  toast(id?'Связь восстановлена · Есть новая версия':withResult?'Нет доступных сдач · Связь восстановлена':'Связь восстановлена',null,id?()=>openAssignment(id):null)
 },320)
}
