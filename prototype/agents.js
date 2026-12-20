(() => {
  const stages = {
    assigned:'Назначено', accepted:'Принято', working:'В работе', question:'Ждёт ответа',
    waiting:'Ждёт возобновления', review:'На проверке', revision:'Доработка',
    completed:'Завершено', rejected:'Отклонено', failed:'Ошибка выполнения', refused:'Отказ агента', cancelled:'Поручение отменено'
  };
  const permissions={
    read_project:'Читать контекст проекта', read_task:'Читать карточки задач проекта',
    read_busy:'Видеть занятость владельца без деталей', propose_reschedule:'Предлагать перенос проверки',
    create_task:'Создавать задачи', change_due:'Менять сроки', assign_task:'Назначать исполнителей'
  };
  function account(projects=[],token=false){
    return {projects,token,role:'Executor',paused:false,interval:0,rights:token?['propose_reschedule']:[]};
  }
  S.agents=Object.assign(Object.create(null),{'Мира':account(['ВКР','Учёба'],true),'Лев':account(['ВКР'],true)});
  window.agentNames=()=>Object.keys(S.agents);
  window.renameAgentProject=(from,to)=>{
    for(const a of Object.values(S.agents)) a.projects=a.projects.map(p=>p===from?to:p).filter(Boolean);
  };
  const stopped = t => ['rejected','refused','failed','cancelled'].includes(t.stage);
  const tasks = () => S.tasks.filter(t => t.agent && !t.archived && !t.deleted);
  const access=name=>S.agents[name];
  window.agentEnabled=(name,projectName)=>{
    const a=access(name);
    return !!a?.token&&!a.paused&&(projectName===undefined||!!projectName&&S.projects.includes(projectName)&&a.projects.includes(projectName));
  };
  window.assignmentBlock=(name,projectName)=>{
    const a=access(name);
    if(!a) return 'Агент не найден';
    if(!projectName) return 'Входящие доступны только вам. Выберите проект.';
    if(a.paused) return 'Доступ агента приостановлен';
    if(!a.token) return 'У агента нет активного токена';
    if(a.role!=='Executor') return 'Для поручения нужна роль исполнителя';
    if(!agentEnabled(name,projectName)) return 'В настройках агента разрешите доступ к проекту «'+projectName+'»';
    return '';
  };
  window.canAssign=(name,projectName)=>!assignmentBlock(name,projectName);
  window.agentStatus = t => stages[t.stage] || 'Назначено';
  const demoClock = () => window.ownerClock?.()||'09:24';
  const time = m => [Math.floor(m/60)%24,m%60].map(n=>String(n).padStart(2,'0')).join(':');
  const reserve = t => t.review && t.time != null ? (t.rebind?'Прежний резерв ':'Проверка ')+stamp(t.day)+' · '+time(t.time)+'–'+time(t.time+t.duration) : '';
  const btn = (key,label,style='') => `<button type="button" class="ag-btn ${style}" data-ag="${key}">${label}</button>`;
  const link = (key,label) => `<button type="button" class="ag-link" data-ag="${key}">${label}</button>`;
  const avatar = name => `<span aria-hidden="true" class="ag-badge ${name==='Лев'?'ag-alt':''}">${esc(name[0])}</span>`;
  const note = text => `<div class="ag-note">${text}</div>`;
  const meta = text => `<div class="ag-meta">${text}</div>`;
  const row = text => `<div class="ag-line ag-gap">${text}</div>`;
  const action = ev => ev.target.closest('[data-ag]')?.dataset.ag;
  const draft = new Map();
  let foldedQuestion, pinnedQuestion, eventOrder=0;
  const keyOf = (t,kind='answer') => JSON.stringify([t.id,t.agent,t.attempt,t.version,kind,
    kind==='answer'?[t.questionId,t.question]:null]);
  function log(t,text,author='Вы',body='') {
    if(author===t.agent&&access(author)){
      const a=access(author);
      a.contact=demoClock();a.lastMessage=Date.now();a.late=false;
    }
    t.events.push({author,text,body,at:demoClock(),attempt:t.attempt,order:++eventOrder});
  }
  function submit(t) {
    if(t.stage==='review'){
      t.rebind=!!reserve(t);
      delete t.proposal;
      log(t,'Проверка версии '+t.version+' закрыта из-за замены результата',t.agent);
      t.wait='только что';t.decisionDue='';
    }
    if(t.optionalQuestion){log(t,'Необязательный вопрос закрыт при сдаче');t.optionalQuestion=false}
    const n = ++t.version;
    const body = t.id==='t1'
      ? 'Два подхода к планированию\n\nПостановка цели задаёт измеримый результат, например «сравнить пять статей». План «если — то» уточняет, когда приступить к работе, например «после семинара заполню первую строку таблицы». Оба подхода можно совместить.'
        + (n>1?'\n\nПервоисточники\nLocke & Latham (2002) · doi.org/10.1037/0003-066X.57.9.705\nGollwitzer (1999) · doi.org/10.1037/0003-066X.54.7.493':'')
      : t.id==='t2'
        ? 'Сверены 24 записи. Дубли № 12 и № 19 повторяют записи № 3 и № 8. У записи № 7 не указан год издания. После объединения осталось 22 источника.'
        : 'Демонстрационная сдача · '+(t.expected || t.criteria || 'Результат готов');
    log(t,'Версия '+n,t.agent,body);
    t.stage='review';t.wait||='только что';
  }
  window.simulateRemoteResult=()=>{
    if(!S.demo) return '';
    const t=tasks().find(x=>!x.done&&['working','review'].includes(x.stage)&&canAssign(x.agent,x.project));
    if(!t) return '';
    init(t);submit(t);return t.id;
  };
  function init(t) {
    if(t.stage&&t.stage!=='assigned'&&!t.contextRevision){
      t.contextProject=t.project;t.contextRevision=window.projectRevision?.(t.project)
    }
    if(t.events) return;
    t.stage ||= 'assigned';
    t.attempt=1;
    t.version=0;
    t.events=[];
    log(t,'Назначение · '+t.agent);
    if(t.stage!=='assigned') log(t,'Поручение принято',t.agent);
    if(['question','review','working'].includes(t.stage)) log(t,'Начало работы',t.agent);
    if(t.stage==='question'){ t.decisionDue ||= '10:00'; t.wait ||= '24 мин'; log(t,t.question,t.agent); }
    if(t.stage==='review'){ t.wait ||= '12 мин'; t.decisionDue ||= '11:00'; submit(t); }
  }
  const staleUpdate=t=>{
    const a=access(t.agent)
    return ['working','accepted','waiting','revision'].includes(t.stage)&&a?.interval>0&&(a.late||Date.now()-a.lastMessage>a.interval*60000)
  }
  const overdue=t=>t.due&&t.due<TODAY&&!t.done&&!['review','cancelled','completed'].includes(t.stage);
  const requests = () => {
    const active = tasks().filter(t=>!t.done);
    const decisions = active.filter(t=>t.optionalQuestion||overdue(t)||staleUpdate(t)||['question','review','refused','failed','rejected'].includes(t.stage));
    const moves = active.filter(t=>t.proposal && t.review && t.time!=null)
      .map(t=>({...t,moveOnly:true,stage:'proposal'}));
    return decisions.concat(moves).sort((a,b)=>
      Number(b.stage==='question')-Number(a.stage==='question') ||
      (a.due||a.day||'9999').localeCompare(b.due||b.day||'9999') ||
      (a.time??1440)-(b.time??1440));
  };
  window.attentionCount = () => requests().length;
  let previousRequests;
  const requestKey=t=>JSON.stringify([keyOf(t),t.stage,t.moveOnly&&t.proposal]);
  function tagStyle(stage) {
    if(stage==='question'||stage==='proposal') return 'ag-warm';
    if(stage==='completed') return 'ag-ok';
    if(['refused','failed','rejected'].includes(stage)) return 'ag-danger';
    return '';
  }
  function decisionLabel(t) {
    if(t.moveOnly) return 'Перенос';
    if(t.optionalQuestion)return 'Уточнение';
    if(t.stage==='review') return 'Проверить · Версия '+(t.version||1);
    if(t.stage==='question') return 'Ответить';
    return agentStatus(t);
  }
  function info(t) {
    return [t.project,t.agent,staleUpdate(t)&&'Нет свежих данных',overdue(t)&&'Просрочено · '+stamp(t.due),!t.done&&t.decisionDue&&'до '+t.decisionDue,!t.done&&t.wait&&(['question','review'].includes(t.stage))&&(t.wait==='только что'?t.wait:'ждёт '+t.wait)].filter(Boolean).map(esc).join(' · ');
  }
  function question(t,compact=false) {
    const draftText = draft.get(keyOf(t)) || '';
    return `<div class="ag-question">
      ${compact?`<div class="ag-line">${avatar(t.agent)}<div class="ag-grow"><button type="button" data-ag="open" class="ag-link ag-title">${esc(t.title)}</button>${meta(info(t))}</div></div>`:''}
      <div class="ag-text">${esc(t.question)}</div>
      <div class="ag-line"><input class="ag-input ag-grow" aria-label="Ответ агенту" placeholder="Написать ответ…" value="${esc(draftText).replaceAll('"','&quot;')}">
      ${btn('answer',icon('send',14)+' Ответить','ag-main')}</div>
      <div role="status" class="ag-warm"></div>
    </div>`;
  }
  function bindAnswer(host,t) {
    const input=host.querySelector('.ag-question input');
    const key=keyOf(t);
    const status=host.querySelector('[role=status]');
    input.oninput=()=>{
      input.removeAttribute('aria-invalid');
      status.textContent='';
      draft.set(key,input.value);
      if(!dlg.contains(host)) pinnedQuestion=input.value?key:null;
      document.querySelectorAll('.ag-question input').forEach(other=>{
        if(other.dataset.key===key) other.value=input.value;
      });
    };
    input.dataset.key=key;
    const send=()=>{
      if(!input.value.trim()) {input.setAttribute('aria-invalid','true');input.focus();status.textContent='Введите ответ';return;}
      if(findTask(t.id)!==t||!active(t)||t.done||(!t.optionalQuestion&&t.stage!=='question')||keyOf(t)!==key) {status.textContent='Этот вопрос уже закрыт. Текст ответа сохранён.';return;}
      if(S.offline) {status.textContent='Отправка не подтверждена. Восстановите связь и повторите отправку.';return;}
      t.answer=input.value.trim();
      log(t,'Ответ · '+t.answer);
      if(t.optionalQuestion)t.optionalQuestion=false
      else t.stage='waiting';
      t.wait=t.decisionDue='';
      draft.delete(key);
      render();
      if(dlg.contains(host)) return openAssignment(t.id);
      toast('Ответ отправлен');
      if(S.demo){
        const snack=$('#snack'), button=document.createElement('button');
        button.textContent='Продолжить демо';
        button.onclick=()=>{snack.hidden=true;openAssignment(t.id);};
        snack.append(button);
        clearTimeout(toast.timer);
        toast.timer=setTimeout(()=>snack.hidden=true,9000);
      }
    };
    input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();send();}};
    host.querySelector('[data-ag="answer"]').onclick=send;
  }
  const listItem = (t,i,decision,fresh=false) => `<button type="button" class="ag-list ${fresh?'ag-new':''}" data-ag="${i}">${avatar(t.agent)}
    <span class="ag-grow"><strong>${esc(t.title)}</strong>
    <span class="ag-meta">${info(t)}</span>
    ${decision && (t.stage==='question'||t.optionalQuestion)?esc(t.question):''}</span>
    <span class="ag-tag ${tagStyle(t.stage)} ${decision?'ag-decision':''}">${decision?decisionLabel(t):t.stage==='review'?'Версия '+(t.version||1):agentStatus(t)}</span>${icon('chevron-right',14)}</button>`;
  window.renderAttention = (host,compact) => {
    const all=requests(), n=all.length-1;
    all.filter(t=>!t.moveOnly).forEach(init);
    const previous=previousRequests;
    previousRequests=new Set(all.map(requestKey));
    const fresh=t=>previous && !previous.has(requestKey(t));
    const first=all.find(t=>t.stage==='question'&&keyOf(t)===pinnedQuestion)||all[0];
    if(compact&&!first){host.replaceChildren();host.onclick=null;return;}
    let content;
    if(!compact) content=all.map((t,i)=>listItem(t,i,true,fresh(t))).join('') || '<div class="ag-empty">Открытых запросов нет</div>';
    else if(first.stage==='question'){

      const folded=foldedQuestion===keyOf(first);
      const noun=new Intl.PluralRules('ru').select(n);
      content=`<button type="button" class="ag-line ag-heading" data-ag="fold" aria-expanded="${!folded}">
        <span class="ag-grow">Требует моего внимания · ${all.length}</span>${icon(folded?'chevron-right':'chevron-down',16)}</button>`
        +(folded?'':question(first,true)+(n?`<div class="ag-more">${link('all','Ещё '+n+' '+(noun==='one'?'запрос':noun==='few'?'запроса':'запросов')+' →')}</div>`:''));
    } else content=`<button type="button" class="ag-line ag-summary" data-ag="all">${icon('alert')}<span class="ag-grow">Требует моего внимания · ${all.length}</span>${icon('chevron-right')}</button>`;
    host.innerHTML=`<div class="ag-agent ${compact?'':'ag-page'}"><div class="${compact?'ag-today':''}">${content}</div></div>`;
    if(compact){
      const panel=host.querySelector('.ag-question');
      if(panel) bindAnswer(host,first);
      if(all.some(fresh)){
        const target=panel&&fresh(first)?panel:host.querySelector('.ag-heading,.ag-summary');
        target.classList.add('ag-new');
      }
    }
    host.onclick=e=>{
      const k=action(e);
      if(k==='fold'){
        foldedQuestion=foldedQuestion===keyOf(first)?null:keyOf(first);
        renderAttention(host,true);
        host.querySelector('[data-ag="fold"]').focus({preventScroll:true});
      } else if(k==='all') go('attention');
      else if(k==='open') openAssignment(first.id);
      else if(all[k]) openAssignment(all[k].id);
    };
  };
  function release(t) {
    t.wait=t.decisionDue='';
    t.rebind=false;
    t.review=false;
    t.time=null;
    delete t.proposal;
  }
  function conflict(t) {
    const p=t.proposal;
    return !p||!Number.isInteger(p.to)||p.to<0||p.to+p.duration>1440||t.day!==p.day||t.time!==p.from||t.duration!==p.duration||S.tasks.some(x=>
      x!==t&&!x.archived&&!x.deleted&&x.day===p.day&&x.time!=null&&(!x.agent||x.review)
      && x.time<p.to+p.duration&&p.to<x.time+x.duration);
  }
  const demo = (t,body) => !S.demo?'':canAssign(t.agent,t.project)
    ? note(meta('Демо · действия агента')+(body?row(body):'')+(reserve(t)&&!t.proposal&&access(t.agent).rights.includes('propose_reschedule')?row(link('propose','Предложить перенос проверки')):''))
    : note(esc(assignmentBlock(t.agent,t.project))+' · '+link('access','Управление доступом'));
  const result = text => esc(text).replace(/doi\.org\/[a-zA-Z0-9./-]+/g, url =>
    `<a href="https://${url}" target="_blank" rel="noopener">${url} ↗</a>`);
  function review(t,stale) {
    const n=t.version-(stale?1:0);
    const v=t.events.find(e=>e.attempt===t.attempt&&e.text==='Версия '+n&&e.body);
    return `<strong>Версия ${n}</strong> · ${esc(v.author)} · ${v.at}
      <div class="ag-result">${result(v.body)}</div>`
      +(stale?note('Есть новая версия. '+link('latest','Открыть версию '+t.version)):'');
  }
  function reviewActions(t) {
    return `<div class="ag-line ag-actions">${btn('approve','Принять версию '+t.version,'ag-main')}
      ${btn('return','Вернуть на доработку')}</div>`;
  }
  function body(t,mode) {
    if(['reject','return','cancel'].includes(mode)) {
      const revising=mode==='return';
      return `<label>${revising?'Замечание к версии '+t.version:'Завершить попытку? Задача останется открытой.'}
        <textarea class="ag-input ag-gap" rows="3" placeholder="${revising?'Добавь ссылки на первоисточники':'Укажите причину'}"></textarea></label>
        ${row(btn('confirm',revising?'Отправить замечание':mode==='cancel'?'Отменить поручение':'Окончательно отклонить',revising?'ag-main':'ag-danger')+btn('back','Назад'))}`;
    }
    if(t.stage==='question') return question(t)+(reserve(t)&&!t.proposal?demo(t,''):'');
    if(t.stage==='review') return review(t,mode==='stale');
    if(stopped(t)) return note(esc(t.reason))+row(btn('retry','Повторить','ag-main')+btn('self','Продолжить самому')+btn('edit','Изменить условия'));
    if(t.stage==='completed') return 'Вы приняли версию '+t.version+'.'+note('<div class="ag-result">'+result(t.events.filter(e=>e.body).at(-1).body)+'</div>');
    const steps={
      assigned:['accept','Принять поручение'],
      accepted:['start','Начать работу'],
      working:['submit','Сдать версию '+(t.version+1)],
      waiting:['resume','Подтвердить возобновление'],
      revision:['resume','Подтвердить доработку']
    };
    return (t.optionalQuestion?note('Без остановки работы')+question(t):'')+(!S.demo?meta('Следующий шаг за агентом'):'')+demo(t,btn(...steps[t.stage],'ag-main')+
      (t.stage==='working'?(t.optionalQuestion?'':btn('ask','Задать вопрос')+btn('optional','Уточнить без остановки'))+btn('update','Сообщить прогресс')+btn('failure','Сообщить об ошибке'):'')+btn('refuse','Отказаться'));
  }
  function history(t) {
    const saved=[];
    for(const [key,text] of draft){
      const [id,agent,attempt,version,kind,question]=JSON.parse(key);
      if(t.id!==id||!text) continue;
      const label={answer:'Ответ',return:'Замечание',cancel:'Отмена',reject:'Отклонение'}[kind];
      const closed=kind==='answer'&&(t.stage!=='question'||keyOf(t)!==key);
      saved.push(note(meta('Черновик · '+label+' · '+esc(agent)+' · Попытка '+attempt+
        (version?' · Версия '+version:''))+(closed?'Вопрос закрыт. ':'')+
        (question?esc(question[1])+'<br>':'')+esc(text)));
    }
    return `<div>${saved.join('')}
      ${t.events.slice().reverse().map(e=>`<div class="ag-event">${meta('Попытка '+e.attempt+' · '+esc(e.author)+' · '+e.at)}${esc(e.text)}
      ${e.body?`<div class="ag-result">${result(e.body)}</div>`:''}</div>`).join('')}</div>`;
  }
  function proposal(t) {
    if(!reserve(t)) return '';
    if(!t.proposal) return '';
    const p=t.proposal;
    return note(`Перенос проверки · ${stamp(p.day)} · ${time(p.from)} → ${time(p.to)}–${time(p.to+p.duration)}
      ${conflict(t)?'<div class="ag-warm">Интервал занят или изменён. Исходный резерв не переносился.</div>':''}
      ${row(btn('move','Согласовать','ag-main')+btn('decline','Отклонить перенос'))}`);
  }
  window.openAssignment = (id,mode='',tab='result') => {
    const t=tasks().find(x=>x.id===id);
    if(!t) return;
    init(t);
    const open=!stopped(t)&&!t.done;
    const expanded=dlg.open&&dlg.classList.contains('expanded');
    const reviewing=t.stage==='review'&&mode!=='stale';
    const writing=['reject','return','cancel'].includes(mode);
    const tabs={result:'Результат',terms:'Условия',history:'История'};
    const criteria=t.criteria?note(meta('Критерии готовности')+esc(t.criteria)):'';
    const feedback=t.feedback?note(meta('Ваше замечание к версии '+t.feedback.n)+esc(t.feedback.text)):'';
    const current=projectRevision(t.project)
    const changed=t.contextRevision&&(t.contextProject!==t.project||current!==t.contextRevision)
    const context=t.contextRevision?note(meta('При принятии · '+esc(t.contextProject)+' · №'+t.contextRevision)
      +link('accepted-context','Открыть принятую редакцию')
      +(changed?row('Контекст обновился · '+esc(t.project)+' · №'+current+link('current-context','Посмотреть')):'')):''
    const terms=context+note(meta('Ожидаемый результат')+esc(t.expected||t.title)+meta('Проверяете вы'))+
      (t.restrictions?note(meta('Ограничения')+esc(t.restrictions)):'')+
      (t.links||[]).map(u=>note('Внешний источник · '+esc(u))).join('')+(t.description?row(esc(t.description)):'')+criteria+(t.answer?note(meta('Ваш ответ')+esc(t.answer)):'');
    const owner=open&&!writing?`<details class="ag-extra"><summary>Другие действия</summary>
      ${row(btn('edit',icon('edit',14)+' Изменить')+btn('cancel','Отменить поручение','ag-danger')+
        (reviewing?btn('reject','Окончательно отклонить','ag-danger'):''))}</details>`:'';
    const frame=modal(`<div class="ag-agent">
      <div class="ag-line">${avatar(t.agent)}<span class="ag-grow">${esc(t.project||'Без проекта')} · ${esc(t.agent)}</span>
      <button type="button" class="ag-icon ag-expand" data-ag="expand" aria-pressed="${expanded}" aria-label="Развернуть или свернуть" title="Развернуть или свернуть">${icon("expand")}</button><button type="button" class="ag-icon" aria-label="Закрыть" data-ag="close">${icon('x')}</button></div>
      <h2 class="ag-head">${esc(t.title)}</h2>
      <div class="ag-line"><span class="ag-tag ${tagStyle(t.stage)}">${agentStatus(t)}</span>${meta('Попытка '+t.attempt)}
      ${open?link('schedule',reserve(t)||'Запланировать проверку'):''}</div>
      ${changed&&tab!=='terms'?row(link('terms','Контекст проекта обновился · №'+current)):''}
      ${staleUpdate(t)?note('Нет свежих данных · Проверьте состояние агента'):''}
      ${t.progress&&!t.done?meta('Последний прогресс · '+esc(t.progress)):''}
      ${t.rebind&&reserve(t)?note('Резерв остался за предыдущей версией. Применить к версии '+t.version+'?'+row(btn('rebind','Подтвердить резерв','ag-main')+btn('free-old','Освободить время'))):''}
      <div class="ag-tabs" role="group" aria-label="Разделы поручения">${Object.entries(tabs).map(([k,label])=>
        `<button type="button" aria-pressed="${tab===k}" data-ag="${k}">${label}</button>`).join('')}</div>
      ${tab==='history'?history(t):tab==='terms'?(terms||note('Условия не указаны'))+owner:
        (writing?'':criteria+feedback+(t.stage==='waiting'&&t.answer?note(meta('Ваш ответ')+esc(t.answer)):''))+body(t,mode)+(open&&!writing?proposal(t):'')
        +owner+(reviewing&&!writing?demo(t,btn('replace','Заменить версию во время чтения')):'')}
      <div class="ag-alert" role="alert"></div>
      ${reviewing&&!writing&&tab==='result'?reviewActions(t):''}
    </div>`).querySelector('.ag-agent');
    if(expanded) dlg.classList.add('expanded');
    const field=frame.querySelector('textarea');
    const draftKey=keyOf(t,mode);
    if(field){
      field.value=draft.get(draftKey)||'';
      field.oninput=()=>{field.setCustomValidity('');draft.set(draftKey,field.value);};
      field.focus();
    }
    if(frame.querySelector('.ag-question')) bindAnswer(frame,t);
    const snapshot=()=>JSON.stringify([t.stage,t.attempt,t.version,t.agent,t.done,t.proposal]);
    const state=snapshot();
    frame.onclick=e=>{
      const k=action(e);
      if(!k||k==='answer') return;
      if(k==='expand'){
        frame.querySelector('.ag-expand').setAttribute('aria-pressed',String(dlg.classList.toggle('expanded')));
        return;
      }
      if(k==='close') return closeModal();
      if(k==='access'){closeModal();go('agents');return;}
      if(t!==findTask(id)||!active(t)||state!==snapshot()) return openAssignment(id);
      if(Object.hasOwn(tabs,k)){
        openAssignment(id,mode,k);
        dlg.querySelector('.ag-tabs [aria-pressed=true]').focus();
        return;
      }
      if(k==='accepted-context')return projectContext(t.contextProject,t.contextRevision,true)
      if(k==='current-context')return projectContext(t.project,current,true)
      if(k==='edit') return editTask(id);
      if(k==='schedule') return showTime(id);
      if(['reject','return','cancel','back','latest'].includes(k)) return openAssignment(id,k);
      if(S.offline) { frame.querySelector('.ag-alert').textContent='Нет связи. Изменения не сохранены.'; return; }
      let next='';
      const agentStep=['optional','update','failure','accept','start','resume','submit','replace','ask','refuse','propose'].includes(k);
      if(agentStep&&!S.demo) return;
      if((agentStep||k==='retry')&&!canAssign(t.agent,t.project)) return toast(assignmentBlock(t.agent,t.project));
      if(k==='propose'&&!access(t.agent).rights.includes('propose_reschedule')) return toast('Нет права предлагать перенос');
      const progress=(stage,text)=>{t.stage=stage;if(stage==='question')t.wait='только что';log(t,text,t.agent);};
      const end=(stage,reason)=>{t.optionalQuestion=false;release(t);t.stage=stage;t.reason=reason;log(t,stages[stage]+' · '+reason,agentStep?t.agent:'Вы');};
      switch(k){
        case 'accept': t.contextProject=t.project;t.contextRevision=projectRevision(t.project);progress('accepted','Поручение принято');break;
        case 'update':
          t.progress=t.progress==='50 %'?'80 %':'50 %'
          log(t,'Готово · '+t.progress,t.agent);break;
        case 'failure':end('failed','Не удалось получить материалы');break;
        case 'start': progress('working','Начало работы');break;
        case 'resume': progress('working','Работа возобновлена');break;
        case 'optional':
          t.optionalQuestion=true;t.questionId=(t.questionId||0)+1;
          t.question='Добавить краткое резюме?';t.answer='';log(t,t.question,t.agent);break;
        case 'ask':
          t.questionId=(t.questionId||0)+1;
          t.question=t.id==='t1'?'Включить в обзор статьи на английском?':'Есть дополнительные требования к результату?';
          t.answer='';
          progress('question',t.question);break;
        case 'refuse': end('refused','Агент не сможет завершить работу в срок');break;
        case 'replace':
          t.rebind=!!reserve(t);delete t.proposal;
          next='stale';submit(t);break;
        case 'rebind': t.rebind=false;log(t,'Резерв подтверждён для версии '+t.version);break;
        case 'free-old': release(t);log(t,'Прежний резерв освобождён');break;
        case 'submit': submit(t);break;
        case 'approve':
          if(openChildren(t.id)){
            return askAction('Есть открытые подзадачи. Принять результат и завершить только основную задачу?','Принять версию '+t.version,()=>{
              if(!allowed()||state!==snapshot())return openAssignment(id)
              t.done=true;t.stage='completed';release(t);advanceSeries(t);log(t,'Принята версия '+t.version);render();openAssignment(id)
            })
          }
          t.done=true;t.stage='completed';release(t);advanceSeries(t);
          log(t,'Принята версия '+t.version);break;
        case 'confirm': {
          const value=field.value.trim();
          if(!value) {field.setCustomValidity(mode==='return'?'Добавьте замечание':'Укажите причину');field.reportValidity();return;}
          draft.delete(draftKey);
          if(mode==='return'){
            t.stage='revision';t.feedback={text:value,n:t.version};release(t);
            t.wait=t.decisionDue='';
            log(t,'Доработка версии '+t.version+' · '+value);
          } else end(mode==='cancel'?'cancelled':'rejected',value);
          break;
        }
        case 'self':
          log(t,'Продолжить самому');t.agent='';t.stage='';closeModal();render();return;
        case 'retry':
          t.attempt++;t.version=0;t.contextRevision=t.contextProject=null;t.progress='';t.stage='assigned';t.feedback=null;t.answer='';
          log(t,'Повторное назначение · '+t.agent);break;
        case 'propose':
          if(t.time==null||!t.review||t.time+2*t.duration>1440&&t.time<t.duration)return toast('Для переноса не хватает времени в этом дне. Выберите другой день.')
          t.proposal={from:t.time,day:t.day,duration:t.duration,to:t.time+2*t.duration<=1440?t.time+t.duration:t.time-t.duration};
          log(t,'Предложен перенос на '+stamp(t.day)+' · '+time(t.proposal.to),t.agent);break;
        case 'move':
          if(conflict(t)){toast('Конфликт. Перенос не выполнен');return openAssignment(id);}
          t.time=t.proposal.to;delete t.proposal;log(t,'Проверка перенесена на '+stamp(t.day)+' · '+time(t.time));break;
        case 'decline': delete t.proposal;log(t,'Перенос отклонён');break;
        default:return;
      }
      render();openAssignment(id,next);
    };
  };
  function configure(name){
    const a=access(name)||account();
    const check=(field,value,label,checked)=>`<label class="ag-check"><input type="checkbox" name="${field}" value="${esc(value)}" ${checked?'checked':''}>${esc(label)}</label>`;
    const form=modal(`<form class="ag-agent ag-config">
      <h2 class="ag-head">${name?esc(name):'Новый агент'}</h2>
      ${name?'':'<label>Имя<input class="ag-input" name="alias" maxlength="40" required autocomplete="off"></label>'}
      <label>Роль<select class="ag-input" name="role"><option value="Executor">Исполнитель · Executor</option>
      <option value="Viewer">Наблюдатель · Viewer</option></select></label>
      <div class="ag-meta" id="ag-role"></div>
      <fieldset><legend>Проекты</legend>
      ${S.projects.map(p=>check('projects',p,p,a.projects.includes(p))).join('')||meta('Нет проектов')}
      ${meta('Входящие и детали личных встреч закрыты.')}</fieldset>
      <fieldset><legend>Дополнительные разрешения в выбранных проектах</legend>
      ${Object.entries(permissions).map(([v,label])=>check('rights',v,label,a.rights.includes(v))).join('')}</fieldset>
      <label>Интервал обновлений, минут<input class="ag-input" type="number" min="0" max="1440" name="interval" required value="${a.interval}"></label>
      ${meta('0 — обновления не ожидаются. Все настройки действуют до перезагрузки.')}
      <div class="ag-alert" role="alert"></div><div class="ag-line ag-actions">
      <button class="ag-btn ag-main">${name?'Сохранить':'Добавить агента'}</button>${btn('close','Отмена')}</div></form>`).querySelector('form');
    const role=form.elements.role;
    role.value=a.role;
    role.onchange=()=>{
      const viewer=role.value==='Viewer';
      form.querySelector('#ag-role').textContent=viewer?'Только чтение. Отметьте, какие данные разрешены.':'Читает условия своих поручений и сообщает о работе.';
      for(const field of form.querySelectorAll('[name=rights]')){
        field.disabled=viewer&&!field.value.startsWith('read_');
        if(field.disabled) field.checked=false;
      }
    };
    role.onchange();
    form.querySelector('[data-ag=close]').onclick=closeModal;
    form.onsubmit=e=>{
      e.preventDefault();
      const data=new FormData(form);
      const alias=name||data.get('alias').trim();
      const error=text=>form.querySelector('.ag-alert').textContent=text;
      if(!alias||!name&&[...agentNames(),'Вы','Я'].some(x=>x.toLowerCase()===alias.toLowerCase())) return error('Введите уникальное имя');
      if(S.offline) return error('Нет связи. Изменения не сохранены.');
      Object.assign(a,{role:role.value,projects:data.getAll('projects'),rights:data.getAll('rights'),interval:+data.get('interval'),late:false});
      S.agents[alias]=a;
      closeModal();render();
      if(!name) issue(alias);
    };
  }
  function issue(name){
    access(name).token=true;
    const token='demo-'+crypto.getRandomValues(new Uint32Array(2)).join('-');
    const dialog=modal(`<div class="ag-agent"><strong>${esc(name)} · Демо-токен</strong>
      ${note('<code>'+token+'</code>')}${meta('Показывается один раз. Подключение к серверу в прототипе недоступно.')}
      ${row(btn('close','Закрыть','ag-main'))}</div>`);
    dialog.querySelector('[data-ag="close"]').onclick=closeModal;
  }
  function preview(name){
    const a=access(name);
    if(!agentEnabled(name)) return toast('Доступ закрыт');
    a.contact=demoClock();
    const cards=S.tasks.filter(t=>active(t)&&agentEnabled(name,t.project)&&
      (a.rights.includes('read_task')||a.role==='Executor'&&t.agent===name));
    const dialog=modal(`<div class="ag-agent"><h2 class="ag-head">Доступно агенту · ${esc(name)}</h2>
      ${meta('Демо · чтение не меняет статус поручений')}
      ${a.rights.includes('read_project')?note('Проекты · '+a.projects.map(esc).join(', ')):''}
      ${cards.map(t=>{
        const mine=t.agent===name&&a.role==='Executor';
        const full=a.rights.includes('read_task');
        return note('<strong>'+esc(full?t.title:t.expected||t.criteria||'Поручение '+t.id)+'</strong>'+
          (full?row(esc(t.description)):meta('Только условия'))+
          (full&&t.expected?row('Результат · '+esc(t.expected)):'')+
          (t.criteria?row('Критерии · '+esc(t.criteria)):'')+
          (t.restrictions?row('Ограничения · '+esc(t.restrictions)):'')+
          (mine&&a.rights.includes('read_project')&&t.contextRevision&&agentEnabled(name,t.contextProject)?
            meta('При принятии · '+esc(t.contextProject)+' №'+t.contextRevision+' · сейчас '+esc(t.project)+' №'+projectRevision(t.project)):'')+
          (mine?row(esc(agentStatus(t)))+meta(esc(t.stage==='revision'?t.feedback?.text||'':stopped(t)?t.reason||'':t.answer||t.feedback?.text||'')):''));
      }).join('')||note('Нет доступных задач')}
      ${row(btn('close','Закрыть','ag-main'))}</div>`);
    dialog.querySelector('[data-ag="close"]').onclick=closeModal;
  }
  window.renderAgents = host => {
    const names=agentNames();
    const all=tasks();
    all.forEach(init);
    host.innerHTML=`<div class="ag-agent ag-page">
      ${row(btn('add',icon('plus',14)+' Добавить агента','ag-main'))}
      <div class="ag-gap">${names.map((name,i)=>{
        const a=access(name);
        const assignments=all.filter(t=>t.agent===name);
        const projects=a.projects.map(esc);
        const current=assignments.filter(t=>!t.done&&!stopped(t));
        const latest=assignments.flatMap(t=>t.events).filter(e=>e.author===name).sort((a,b)=>b.order-a.order)[0];
        const state=a.paused?'Приостановлен':!a.token?'Токен отозван':!current.length?'Свободен':
          current.some(t=>t.stage==='question')?'Ждёт ответа':current.some(t=>t.stage==='working')?'В работе':agentStatus(current[0]);
        return `<section class="ag-card"><div class="ag-line">${avatar(name)}<strong class="ag-grow">${esc(name)}</strong>
          <span class="ag-tag">${state}</span></div>
          ${row(meta((a.role==='Viewer'?'Наблюдатель':'Исполнитель')+' · '+(projects.join(', ')||'Нет проектов')))}
          ${a.contact?row(meta('Последнее обращение · '+esc(a.contact))):''}
          ${a.interval&&latest&&(a.late||Date.now()-a.lastMessage>a.interval*60000)?'<div class="ag-warm">Нет свежих данных · интервал '+a.interval+' мин</div>':''}
          ${row(meta(latest?'Последнее сообщение · '+latest.at+' · '+esc(latest.text):'Нет сообщений от агента'))}
          ${row('<strong class="ag-grow">Поручения · '+assignments.length+'</strong>'+btn('calendar-'+i,icon('calendar',14)+' Расписание'))}
          ${[...current,...assignments.filter(t=>!current.includes(t))].map(t=>listItem(t,all.indexOf(t),false)).join('') || meta('Нет поручений')}
          <details class="ag-settings"><summary>Настройки агента</summary>
          ${row(meta(a.rights.map(r=>permissions[r]).join(' · ')||'Без дополнительных разрешений'))}
          ${row(btn('configure-'+i,'Роль и доступ')+(S.demo&&agentEnabled(name)?btn('preview-'+i,'Что видит агент')+(latest?btn('delay-'+i,'Демо · задержка обновлений'):'') :''))}
          ${row(meta(a.token?'Токен активен':'Токен отозван'))}
          ${row(btn('pause-'+i,a.paused?'Возобновить доступ':'Приостановить')+
              btn('issue-'+i,a.token?'Заменить токен':'Выдать токен')+
              (a.token?btn('revoke-'+i,'Отозвать','ag-danger'):''))}
          </details>
        </section>`;
      }).join('')}</div>
      ${row(btn('pause-all','Приостановить всех'))}
      ${meta('Приостановка ограничивает доступ к трекеру. Внешние процессы продолжают работу.')}
    </div>`;
    host.onclick=e=>{
      const k=action(e);
      if(!k) return;
      if(all[k]) return openAssignment(all[k].id);
      const [op,i]=k.split('-');
      if(op==='calendar') return openAgentCalendar(names[i]);
      if(S.offline) return toast('Нет связи. Изменения не сохранены.');
      if(op==='add') return configure();
      if(op==='configure') return configure(names[i]);
      if(op==='preview'){preview(names[i]);render();return;}
      const a=access(names[i]);
      if(i==='all') names.forEach(name=>access(name).paused=true);
      else if(op==='pause') a.paused=!a.paused;
      else if(op==='revoke') a.token=false;
      else if(op==='delay'){a.interval||=15;a.late=!a.late;}
      else if(op==='issue') issue(names[i]);
      render();
    };
  };
})();
