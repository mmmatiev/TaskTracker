const {chromium}=require("playwright"),assert=require("node:assert/strict")
;(async()=>{let b=await chromium.launch({executablePath:process.env.CHROMIUM_PATH});try{
let p=await b.newPage({viewport:{width:1366,height:840}});p.setDefaultTimeout(5000);let errors=[];p.on('pageerror',e=>{errors.push(e.message);console.log('ERROR',e.message,e.stack?.slice(0,200))})
let base=require('url').pathToFileURL(__dirname+'/index.html').href
await p.goto(base)
let ev=s=>p.evaluate(s),click=s=>p.locator(s).first().click(),key=s=>p.keyboard.press(s),wait=ms=>p.waitForTimeout(ms),ag=k=>click('[data-ag="'+k+'"]'),fill=(s,v)=>p.fill(s,v),submit=()=>ev("$('#inside form').requestSubmit()"),size=async width=>{await p.setViewportSize({width,height:760});await wait(100)}

// Повторы и условия поручения
{
await p.goto(base); await p.reload(); await size(1366)
await ev("quickAdd(TODAY);let f=$('.ed-form').elements;f.title.value='Личный заголовок';f.description.value='Личные заметки';f.project.value='ВКР';f.project.dispatchEvent(new Event('change'));f.frequency.value='weekly';f.frequency.dispatchEvent(new Event('change'));f.comment.value='Тест';$('.ed-add').click()")
await ev("$('.ed-items input[type=text]').value='Шаг'");await submit()

assert.equal(await ev("S.tasks.filter(t=>t.seriesId).length"),2)
await ev("let first=S.tasks.find(t=>t.seriesId);first.sub[0].done=true;scheduleTask(first.id,'2026-12-22',800,30);window.second=S.tasks.find(t=>t.occurrence==='2026-12-28');editTask(second.id)")
assert(await ev("!second.sub[0].done&&second.day==='2026-12-28'"))
await p.selectOption('[name=agent]','Мира');await fill('[name=expected]','Сводка');await fill('[name=restrictions]','Без публикации');await fill('[name=criteria]','3 пункта');await submit()
assert(await ev("second.expected==='Сводка'&&second.restrictions==='Без публикации'"))
await ag('accept');await ag('start');await ag('submit')
assert(await ev("second.events.at(-1).body.includes('Сводка')&&!second.events.at(-1).body.includes('Личн')"))
await ag('approve');assert.equal(await ev("S.tasks.filter(t=>t.seriesId).length"),3)
await key('Escape');await ev("scheduleTask('t1','2026-12-26',0,800);openAssignment('t1')");await ag('propose');assert(await ev("!findTask('t1').proposal"));await key('Escape')
await ev("go('today')");await fill('#attention input','Прежний ответ');await ag('answer');await click('#snack button');await ag('resume');await ag('submit');await ag('return');await fill('dialog textarea','Нужны ссылки');await ag('confirm');await key('Escape');await ev("go('agents')");await click('.ag-settings summary');await ag('preview-0');assert(await ev("$('#inside').innerText.includes('Нужны ссылки')&&!$('#inside').innerText.includes('Прежний ответ')&&!$('#inside').innerText.includes('Личные заметки')"));console.log('5 ok')
}
// Вход, настройки, поиск и редакции
{
await p.goto(base); await p.reload(); await size(1366)
await p.goto(base+'?login=1')
await fill('[name=login]','owner');await fill('[name=password]','bad');await click('#ownerLogin button');assert(await ev("!!$('#ownerLogin [role=alert]').textContent"));await fill('[name=password]','demo');await click('#ownerLogin button')
await ev("go('settings')")
await p.selectOption('[name=timezone]','Asia/Yekaterinburg');await p.selectOption('[name=weekStart]','7');await fill('[name=start]','08:00');await click('#scheduleSettings button')
assert.equal(await ev("findTask('t10').time"),660);assert.equal(await ev("ownerClock()"),'11:24')
await ev("go('calendar')");assert.equal(await ev("$('.cal-col').dataset.day"),"2026-12-20")
await ev("go('search')");await click('#filterBox summary');await p.selectOption('[name=due]','late');assert.equal(await ev("$$('.taskline').length"),1)
await ev("go('today');toggleOffline()");await click('#lost button:last-child');await wait(460);assert.equal(await ev("findTask('t2').version"),2)
await p.goto(base);await ev("go('project',0);projectContext(project)");await fill('[name=markdown]','Изменённая инструкция');await submit();await ev("openAssignment('t1','', 'terms')");await ag('accepted-context');assert.equal(await ev("$('[name=markdown]').value"),'');await key('Escape')
await ev("go('today')");await fill('#attention input','Да');await ag('answer');await click('#snack button');await ag('resume');await ag('update');await ag('submit');await ag('return');await fill('dialog textarea','Добавь ссылки');await ag('confirm');await ag('resume');await ag('submit');await ag('approve');assert(await ev("findTask('t1').done"));console.log('OK integration')
}
// Дерево задач, уведомления и права
{
await p.goto(base); await p.reload(); await size(1366)
await ev("go('today')");await fill('#attention input','Да');await ag('answer');await click('#snack button');await ag('resume');await ag('optional');await fill('dialog .ag-input','Да, добавь');await ag('answer');assert(await ev("findTask('t1').stage==='working'&&!findTask('t1').optionalQuestion"));await key('Escape')
await ev("go('project',0);editSection()");await fill('.pr-form input','Анализ');await submit();assert(await ev("projectSections('ВКР').includes('Анализ')"))
await key('Escape');await ev("editTask('t4')");await p.selectOption('[name=section]','Анализ');await submit()
await ev("quickAdd(TODAY,null,30,'task','t4')");await fill('.ed-title','Дочерняя');await submit();await ev("editTask('t4')");await p.selectOption('[name=project]','Учёба');await submit();await click('.prompt .primary');assert(await ev("findTask('t4').project==='Учёба'&&S.tasks.find(t=>t.parentId==='t4').project==='Учёба'"))
await ev("go('today')");await click('#tick-t5');await wait(550);assert(await ev("!!$('#doneRows #row-t5')"));await click('#toggleDone');await click('#tick-t6');await wait(550);assert(await ev("$('#doneRows').hidden"));await click('#snack button');assert(!await ev("$('#doneRows').hidden"))
await ev("go('agents');Object.assign(findTask('t1'),{expected:'AAA',restrictions:'BBB'});S.agents['Мира'].rights.push('read_task')");await click('.ag-settings summary');await ag('preview-0');assert(await ev("$('#inside').innerText.includes('AAA')&&$('#inside').innerText.includes('BBB')"))
await key('Escape');await ag('pause-all');assert(!await ev("agentEnabled('Мира')"))
console.log('more checks ok')
}
// Планирование и мобильная приёмка
{
await p.goto(base); await p.reload(); await size(1366)
await ev("go('inbox')");await fill('#rapid input','Проверить даты 147');await key('Enter')
await ev("editTask(S.tasks[0].id)");await p.selectOption('[name=project]','ВКР');await fill('[name=day]','2026-12-21');await submit();await click('.prompt .primary');await ev("go('today');showTime(S.tasks[0].id)");await click('#inside .primary')
assert(await ev("S.tasks.filter(t=>t.title==='Проверить даты 147').length===1&&S.tasks[0].time===570"))
await p.reload();await ev("scheduleTask('t1',TODAY,750,30)");let free=await ev("$('[data-do=free]').innerText");await click('[data-do=lanes]');await click('[data-do=agent0]');assert.equal(await ev("$('[data-do=free]').innerText"),free);assert(await ev("!!$('.cal-agent')"));await click('[data-do=free]');assert(await ev("!$('.cal-pop').innerText.includes('12:30–13:00')"))
await p.reload();await ev("openAssignment('t1')");await ag('propose');await ev("S.tasks.push(task('Занято','',TODAY,630))");await ag('move');assert(await ev("findTask('t1').time===600&&S.tasks.at(-1).time===630"));await ag('decline');await key('Escape')
await ev("unschedule('t1');go('today')");await fill('#attention input','Да');await ag('answer');await click('#snack button');await ag('resume');await ag('submit');assert(await ev("findTask('t1').stage==='review'&&findTask('t1').time===null"));await ag('replace');assert(!await ev("!!$('[data-ag=approve]')"));await ag('latest');await ag('approve');await key('Escape')
await p.reload();await size(390);await ev("openAssignment('t1')");await ag('schedule');await fill('#tt','12:30');await click('#inside .primary');assert(await ev("findTask('t1').time===750"))
await fill('#attention input','Да');await ev('toggleOffline()');await ag('answer');assert(await ev("findTask('t1').stage==='question'"));await click('#lost button');await wait(420);assert.equal(await p.inputValue('#attention input'),'Да');await ag('answer');await click('#snack button');await ag('resume');await ag('submit');await ag('approve');assert(await ev("findTask('t1').done"));console.log('T1, C1-3, A4, U1 ok')
}
// Разделы, темы и размеры окна
{
await p.goto(base); await p.reload(); await size(1366)
const bad=[]
for(const w of [320,390,740,768,980,1024,1366]){
await size(w)
for(const theme of ['light','dark']){
await ev("chooseTheme('"+theme+"')")
for(const name of ['today','tasks','calendar','project','agents','settings','search','attention','inbox','archive','trash']){
const issue=await ev("go('"+name+"',0);['#rail','#main','#work','#top','#full','#list','#rows','.cal-scroll','#filterBox','#projectToolbar'].filter(s=>$(s)&&$(s).scrollWidth>$(s).clientWidth+1)")
if(issue.length)bad.push([w,name,issue])
}
for(const op of ['quickAdd(TODAY)',"openAssignment('t2')","projectContext('ВКР')","newProject()"]){
if(await ev(op+";$('#dialog').scrollWidth>$('#dialog').clientWidth+1"))bad.push([w,op]);await key('Escape')
}
await ev('showCatalog()');if(await ev("$('#catalog').scrollWidth>$('#catalog').clientWidth+1"))bad.push([w,'catalog'])
await ev("go('today')")
}}
assert.deepEqual(bad,[])
await p.goto(base.replace('index.html','catalog.html'));assert(!await ev("!!$('.direction')"));await click('.book header button');await ev("go('settings')");assert(!await ev("!!$('#styleAV')"));console.log('done')
}
// Демопароль, Viewer, история и прямая ссылка
{
await p.goto(base); await p.reload(); await size(1366)
await ev("go('settings');changeDemoPassword()");await fill('[name=old]','demo');await fill('[name=next]','demo2');await submit();await fill('[name=login]','owner');await fill('[name=password]','demo2');await click('#ownerLogin button');assert(!await ev('ownerLocked'))
await ev("go('agents')");await ag('add');await fill('[name=alias]','Наблюдатель');await p.selectOption('[name=role]','Viewer');await submit();assert(await ev("S.agents['Наблюдатель'].role==='Viewer'&&!canAssign('Наблюдатель','ВКР')"));await key('Escape')
await ev("go('today')");await fill('#attention input','Да');await ag('answer');await click('#snack button');await ag('resume');await ag('submit');await ag('return');await fill('dialog textarea','Добавь ссылки');await ag('confirm');await ag('resume');await ag('submit');await ag('approve');await ag('history');let history=await ev("$('#inside').innerText");assert(history.includes('Версия 1')&&history.includes('Версия 2')&&history.includes('Добавь ссылки')&&history.includes('Мира'))
await key('Escape');await size(320);await ev("go('today');editTask('t4')");await wait(300);console.log(await ev("[$('.ed-form footer').getBoundingClientRect().bottom,innerHeight]"));assert(await ev("$('.ed-form footer').getBoundingClientRect().bottom<=innerHeight+1"));await key('Escape')
await p.goto(base+'#task=t4');await wait(250);assert.equal(await ev("$('.ed-title').value"),'Написать выводы к главе 2')
console.log('history, password, viewer, mobile and hash ok')
}
assert.deepEqual(errors,[])
}finally{await b.close()}})()
