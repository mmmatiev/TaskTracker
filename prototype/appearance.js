'use strict';
const designParams=new URLSearchParams(location.search)
let catalogOpen=document.body.hasAttribute('data-catalog')
let themeAV=['light','dark','system'].includes(designParams.get('theme'))?designParams.get('theme'):'light'
const systemDark=matchMedia('(prefers-color-scheme: dark)')
function applyAppearance(){
 const root=document.documentElement
 root.dataset.style='agenda'
 root.dataset.theme=themeAV==='system'?(systemDark.matches?'dark':'light'):themeAV
}
applyAppearance()
systemDark.addEventListener('change',()=>{if(themeAV==='system'){applyAppearance();if(catalogOpen)refreshPalette()}})
function chooseTheme(key){
 themeAV=key;applyAppearance()
 if(catalogOpen)refreshPalette()
 else if($('.av-theme'))$('.av-theme').outerHTML=appearanceButton()
 const select=$('#themeAV');if(select)select.value=themeAV
}
function appearanceButton(){
 const dark=document.documentElement.dataset.theme==='dark'
 const label=dark?'Включить светлую тему':'Включить тёмную тему'
 const image=dark?icon('sun',18):'<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10Z"/></svg>'
 return `<button type="button" class="av-theme ib" aria-label="${label}" title="${label}" onclick="chooseTheme('${dark?'light':'dark'}');document.querySelector('.av-theme')?.focus({preventScroll:true})">${image}</button>`
}
function themeControl(){
 return `<label>Тема<select id="themeAV" onchange="chooseTheme(this.value)">${opts([['light','Светлая'],['dark','Тёмная'],['system','Как в системе']],themeAV)}</select></label>`
}
function appearanceSettings(){
 return `<section class="appearance">${themeControl()}<button class="av-link" onclick="showCatalog()">Каталог компонентов →</button></section>`
}
function showCatalog(){
 if(dlg.open)closeModal()
 menuSmall=false;catalogOpen=true;renderCatalog()
 $('#catalog').scrollTop=0;$('#catalog h1').focus({preventScroll:true})
}
function leaveCatalog(){
 catalogOpen=false;$('#catalog').remove();$('#frame').hidden=false
}
function refreshPalette(){
 const tokens=getComputedStyle(document.documentElement)
 for(const node of $$('#catalog [data-color]')){
  const id=node.dataset.color
  node.textContent='--'+id+' · '+tokens.getPropertyValue('--'+id).trim()
 }
}
function catalogSection(id){
 const section=document.getElementById(id)
 section.tabIndex=-1;section.focus({preventScroll:true});section.scrollIntoView()
}
function renderCatalog(){
 document.title='Дизайн-система · Axis Vector'
 $('#frame').hidden=true
 let root=$('#catalog')
 if(!root){
  root=document.createElement('main');root.id='catalog'
  document.body.prepend(root)
 }
 const y=root.scrollTop, focus=document.activeElement?.id
 const names={bg:'Поверхность',fog:'Панель',line:'Граница',ink:'Текст',muted:'Подпись',accent:'Действие',soft:'Выбор',danger:'Ошибка',warning:'Внимание',success:'Успех'}
 const tokens=getComputedStyle(document.documentElement)
 const swatches=Object.entries(names).map(([id,name])=>`<div><i style="background:var(--${id})"></i><b>${name}</b><code data-color="${id}">--${id} · ${tokens.getPropertyValue('--'+id).trim()}</code></div>`).join('')
 root.innerHTML=`<div class="book">
 <header><b>Axis Vector <span> / 1.4.5</span></b><div>${themeControl()}<button class="primary" onclick="go('today')">К задачам →</button></div></header>
 <h1 tabindex="-1">Дизайн-система</h1>
 <nav>${[['palette','Цвет и текст'],['controls','Управление'],['components','Рабочие сценарии']].map(([key,title])=>`<button onclick="catalogSection('${key}')">${title}</button>`).join('')}</nav>
 <p>Календарь в центре · Рабочий экран Axis Vector</p>
 <section id="palette"><h2>Цвет и текст</h2><div class="swatches">${swatches}</div>
 <div class="book-grid"><div><h3>Системный шрифт</h3><strong style="font-size:var(--title)">Сегодня</strong><p style="font-size:var(--subtitle)">Обзор статей</p>Сверить список источников<br><small>Проверка · 10:00–10:30</small></div>
 <div><h3>Отступы · px</h3><div class="ruler">${[1,2,3,4,5,6,8].map(i=>`<span><i style="height:var(--s${i})"></i>${i*4}</span>`).join('')}</div>
 <p>Скругления · 6 / ${parseInt(tokens.getPropertyValue('--radius'))} / 16 px</p>
 <div class="samples">${['sun','calendar','list-todo','bot','archive','clock','settings','search'].map(i=>icon(i,18)).join('')}</div></div></div></section>
 <section id="controls"><h2>Управление и обратная связь</h2><div class="book-grid">
 <div><h3>Действия</h3><div class="samples"><button class="primary" id="trySave">Сохранить</button><button class="secondary" onclick="keysHelp()">Подсказки</button><button class="secondary" disabled>Недоступно</button></div>
 <p id="demoState" role="status">Нажмите «Сохранить», чтобы увидеть состояние загрузки.</p>
 <div class="modes" role="group" aria-label="Режим просмотра">${['Список','Вместе','Календарь'].map((v,i)=>`<button aria-pressed="${i===1}" onclick="for(const b of this.parentElement.children)b.setAttribute('aria-pressed',b===this)">${v}</button>`).join('')}</div></div>
 <div><h3>Поля</h3><label>Название задачи<input id="demoTitle" maxlength="160" placeholder="Например, забрать заказ" aria-describedby="hint"></label><small id="hint">Введите название или оставьте поле пустым и смените фокус.</small>
 <div class="samples"><label>Дата<input type="date" value="${TODAY}"></label><label>Время<input type="time" value="10:00"></label></div>
 <label><input type="checkbox" checked> Показывать завершённые</label></div></div></section>
 <section id="components"><h2>Рабочие сценарии</h2>
 <div class="book-grid"><div><h3>Задача и завершение</h3><div class="taskline"><button class="tick" aria-label="Завершить пример" aria-pressed="false" id="demoTick"><i></i></button><button class="taskname" onclick="go('today');quickAdd(TODAY)"><b>Подготовить обзор статей</b><small><i class="dot" style="background:var(--accent)"></i>ВКР · 1 из 2</small></button></div>
 <p>Галочка · 420 мс. При уменьшении движения состояние меняется сразу.</p><button class="av-link" onclick="go('today');quickAdd(TODAY)">Открыть форму задачи</button></div>
 <div><h3>Планирование и поручения</h3><div class="choices">${[['calendar','calendar','Неделя и резерв проверки'],['attention','messages-square','Вопросы и результаты'],['agents','bot','Исполнители и доступ'],['tasks','list-todo','Задачи и подзадачи']].map(([id,ic,title])=>`<button onclick="go('${id}')">${icon(ic)}${title}</button>`).join('')}</div></div></div>
 <p>Галочка и поля в каталоге учебные. Форма задачи и разделы приложения работают с общим набором данных.</p></section>
 </div>`
 $('#trySave').onclick=ev=>{
  const button=ev.currentTarget, status=$('#demoState')
  button.disabled=true;button.setAttribute('aria-busy','true');status.textContent='Сохранение…'
  setTimeout(()=>{button.disabled=false;button.removeAttribute('aria-busy');status.textContent='Готово · Пример сохранён';status.style.color='var(--success)'},700)
 }
 $('#demoTitle').oninput=$('#demoTitle').onblur=e=>{
  const empty=!e.target.value.trim()
  e.target.setAttribute('aria-invalid',empty)
  $('#hint').textContent=empty?'Укажите название':'Название заполнено'
  $('#hint').style.color=empty?'var(--danger)':'var(--success)'
 }
 $('#demoTick').onclick=e=>{
  const tick=e.currentTarget, line=tick.parentElement
  const on=line.classList.toggle('done')
  tick.setAttribute('aria-pressed',on);tick.setAttribute('aria-label',on?'Вернуть пример в работу':'Завершить пример');tick.firstChild.innerHTML=on?icon('check',13):''
  line.classList.toggle('checking',on);setTimeout(()=>line.classList.remove('checking'),420)
 }
 root.scrollTop=y;if(focus==='themeAV')$('#themeAV').focus({preventScroll:true})
}
