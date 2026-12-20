(() => {
  const options = (values,selected) => values.map(([value,label]) =>
    `<option value="${esc(value)}" ${value===selected?'selected':''}>${esc(label)}</option>`).join('');

  function safeLink(url) {
    try {
      const parsed=new URL(url);
      return /^https?:$/.test(parsed.protocol)&&!parsed.username&&!parsed.password;
    } catch {return false}
  }
  const link=(url,label=url)=>safeLink(url)
    ?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>':esc(label);
  // Only render recognised tokens. Never parse markup produced by another token.
  function markdown(text) {
    return text.split('\n').map(line=>{
      const heading=/^#{1,3} /.test(line);
      const source=line.replace(/^#{1,3} /,'').replace(/^[-*] /,'• ');
      const html=source.split(/(\[[^\]]+\]\(https?:\/\/[^\s)]+\)|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g)
        .map((token,i)=>{
          if(i%2===0) return esc(token);
          if(token.startsWith('[')) return link(token.slice(token.indexOf('](')+2,-1),token.slice(1,token.indexOf('](')));
          if(token.startsWith('**')) return '<strong>'+esc(token.slice(2,-2))+'</strong>';
          const tag=token.startsWith('*')?'em':'code';
          return '<'+tag+'>'+esc(token.slice(1,-1))+'</'+tag+'>';
        }).join('');
      return heading?'<strong>'+html+'</strong>':html;
    }).join('<br>');
  }
  window.recordTaskChange=(t,text,author='Вы',comment=false)=>{
    const entry={text,author,comment,at:stamp(TODAY)+' · '+ownerClock()};
    (t.history??=[]).push(entry);
    return ()=>{t.history=t.history.filter(e=>e!==entry)};
  };
  function activity(t) {
    return [...(t.history||[])].reverse().map(e=>
      '<article><small>'+esc(e.author)+' · '+esc(e.at)+(e.comment?' · Комментарий':' · Действие')+'</small><div>'+
      (e.comment?markdown(e.text):esc(e.text))+'</div></article>').join('')+
      (t.events||[]).slice().reverse().map(e=>'<article><small>Поручение · '+esc(e.author)+' · '+esc(e.at)+'</small><div>'+esc(e.text)+'</div></article>').join('');
  }

  const frequencies=[['','Не повторять'],['daily','Ежедневно'],['weekly','Еженедельно'],['monthly','Ежемесячно']];
  const isoDay=day=>new Date(day+'T12:00Z').getUTCDay()||7;
  function nextDate(rule,start,include=false) {
    const date=new Date(start+'T12:00Z');
    // UTC arithmetic over calendar labels, independent of DST.
    if(!include) date.setUTCDate(date.getUTCDate()+1);
    for(let i=0;i<63;i++,date.setUTCDate(date.getUTCDate()+1)){
      const day=date.toISOString().slice(0,10);
      if(date.getUTCFullYear()>9999||rule.end&&day>rule.end) break;
      if(rule.frequency==='daily'||rule.frequency==='weekly'&&rule.weekdays.includes(isoDay(day))||
        rule.frequency==='monthly'&&date.getUTCDate()===rule.monthDay) return day;
    }
    return '';
  }
  const latest=t=>!S.tasks.some(x=>x.seriesId===t.seriesId&&x.occurrence>t.occurrence);
  function advance(t) {
    if(!t.rule||!latest(t)) return;
    const day=nextDate(t.rule,t.occurrence);
    if(!day) return;
    const {template}=t.rule;
    if(template.project&&!S.projects.includes(template.project)) return;
    const next=task(template.title,template.project,day,null,30,{...structuredClone(template),rule:t.rule,seriesId:t.seriesId,occurrence:day});
    recordTaskChange(next,'Создано по правилу повтора','Система');
    S.tasks.push(next);
    return next;
  }
  window.advanceSeries=advance;
  window.onPersonalDone=t=>{
    const undo=recordTaskChange(t,t.done?'Задача выполнена':'Задача открыта заново');
    const next=t.done&&advance(t);
    const snapshot=JSON.stringify(next);
    return ()=>{
      undo();
      if(next&&JSON.stringify(next)===snapshot&&latest(next)) S.tasks=S.tasks.filter(x=>x!==next);
    };
  };
  function repeatFields(t) {
    const rule=t.rule, start=t.occurrence||t.day||S.day;
    if(t.seriesId&&(!rule||!latest(t)||t.done)) return '<small>Экземпляр серии · '+esc(t.occurrence)+' · Изменения только для этой задачи</small>';
    if(!rule&&(t.done||t.agent)) return '';
    return `<details class="ed-repeat">
      <summary>Повторение <small class="ed-frequency"></small></summary>
      ${rule?`<small>Исходная дата · ${esc(t.occurrence)}</small>
        <label class="ed-choice">Изменения
          <select name="scope"><option value="one">Только этот экземпляр</option>
            <option value="future">Этот и будущие</option><option value="stop">Остановить после этого</option></select>
        </label>`:''}
      <div class="ed-rule">
        <select name="frequency" aria-label="Частота повтора">${options(rule?frequencies.slice(1):frequencies,rule?.frequency||'')}</select>
        <div class="ed-pattern">
          <div class="ed-week">${['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map((d,i)=>
            `<label><input type="checkbox" name="weekday${i+1}" ${(rule?.weekdays||[isoDay(start)]).includes(i+1)?'checked':''}>${d}</label>`).join('')}</div>
          <div class="ed-grid">
            <label>Начало<input type="date" name="startDate" value="${esc(start)}" ${rule?'readonly':''}></label>
            <label>До включительно<input type="date" name="endDate" value="${esc(rule?.end)}"></label>
            <label>Число месяца<input type="number" min="1" max="31" name="monthDay" value="${rule?.monthDay||Number(start.slice(-2))}"></label>
          </div>
          <small>После завершения или пропуска появится следующая личная задача без времени и дедлайна. Месяцы без выбранного числа пропускаются.</small>
        </div>
      </div>
      ${rule&&!t.agent?'<button type="button" class="ed-add ed-skip">Пропустить экземпляр</button>':''}
    </details>`;
  }
  function openLink(){
    const id=location.hash.match(/^#task=(t\d+)$/)?.[1];
    if(!id||dlg.open||window.ownerLocked||typeof catalogOpen!=='undefined'&&catalogOpen) return;
    if(findTask(id)) openTask(id);
    else toast('Задача недоступна в этой сессии');
  }
  window.addEventListener('hashchange',openLink);
  window.addEventListener('load',openLink);
  window.openTaskHash=openLink;
  const templates=()=>new Set(S.tasks.filter(t=>t.rule&&latest(t)&&!t.done&&nextDate(t.rule,t.occurrence)).map(t=>t.rule.template));
  window.sectionSeries=(project,section)=>[...templates()].filter(x=>x.project===project&&x.section===section).map(x=>x.title);
  window.renameSeriesProject=(from,to)=>{for(const x of templates()) if(x.project===from) x.project=to};
  window.renameSeriesSection=(project,from,to)=>{for(const x of templates()) if(x.project===project&&x.section===from) x.section=to};
  const states=[['planned','Запланирована'],['working','В работе'],['paused','На паузе'],['blocked','Заблокирована'],['cancelled','Отменена']];
  window.personalLabel=t=>t.done?'Выполнена':states.find(([k])=>k===t.personalStatus)?.[1]||'Запланирована';

  const drafts=new Map();
  function showEditor(t,creating) {
    const event=t.kind==='event', parent=t.parentId&&findTask(t.parentId);
    const key=creating?'new-'+(t.parentId||t.kind):t.id;
    const draft=drafts.get(key);
    const signature=JSON.stringify([preferences.timezone,t.project,t.section,t.rule,t.personalStatus,t.priority,t.agent,t.stage,t.attempt,t.version,t.day,t.time,t.duration,t.due,t.done,t.review,t.proposal,S.projects]);
    const stale=draft&&draft.signature!==signature;
    const heading=event?(creating?'Новое событие':'Событие'):parent?(creating?'Новая подзадача':'Подзадача'):(creating?'Новая задача':'Задача');
    const name=event?'Название события':'Название задачи';
    const host=modal(`<div class="dh">
      <h2>${heading}</h2>
      <button class="ib ed-expand" type="button" aria-label="Развернуть" title="Развернуть" aria-pressed="false">
        <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" fill="none" stroke-width="1.5"><path d="M2 7V2h5m2 12h5V9M2 2l12 12"/></svg>
      </button>${closeBtn()}
      </div>
      <form class="ed-form" autocomplete="off">
        ${stale?'<small>Параметры изменились. Из черновика восстановлены название, описание и чек-лист. Проверьте проект, исполнителя и время.</small>':draft?'<small>Восстановлен черновик</small>':''}
        ${parent?'<small>В задаче «'+esc(parent.title)+'»</small>':''}
        ${creating||event?'':`<label class="ed-status">${t.agent?esc(agentStatus(t)):
          `<input type="checkbox" class="ed-done" aria-label="${t.done?'Открыть заново':'Завершить задачу'}" ${t.done?'checked':''}>${t.done?'Выполнена':'Открыта'}`}</label>`}
        <input class="ed-title" name="title" maxlength="200" value="${esc(t.title)}" placeholder="${name}" aria-label="${name}" required autofocus>
        <div class="ed-grid">
          ${event?'':`<label>Проект<select name="project">${options([['','Входящие'],...S.projects.map(p=>[p,p])],t.project)}</select></label>
          <label>Исполнитель<select name="agent" ${t.done?'disabled':''}>${options([['','Я'],...[...new Set([...(window.agentNames?.()||['Мира','Лев']),t.agent].filter(Boolean))].map(a=>[a,a])],t.agent)}</select></label>`}
          <label>Дата<input name="day" type="date" value="${esc(t.day)}"></label>
          ${event?'':`<label>Приоритет<select name="priority">${options([[1,'1 · Срочно'],[2,'2 · Высокий'],[3,'3 · Обычный'],[4,'4 · Низкий']],t.priority)}</select></label>`}
        </div>
        ${event?'':`<div class="ed-grid">
          <label>Раздел<select name="section"></select></label>
          ${t.done||t.agent?'':`<label>Состояние<select name="personalStatus">${options(states,t.personalStatus||'planned')}</select></label>
          <label>Причина блокировки<input name="blockedReason" value="${esc(t.blockedReason)}"></label>`}
        </div>`}
        <label class="ed-choice" hidden>Что сделать с выделенным временем?
          <select name="decision"><option value="">Выберите действие</option><option value="keep"></option><option value="clear">Освободить время</option></select>
        </label>
        <details class="ed-plan" ${event||t.time!=null?'open':''}>
          <summary class="ed-caption"></summary>
          <div class="ed-grid ed-times">
            <label>Начало<input name="time" type="time" value="${t.time==null?'':hm(t.time)}" ${event?'required':''}></label>
            <label hidden>Длительность, мин<input name="duration" type="number" min="1" max="1440" value="${t.duration}" required></label>
          </div>
          <button type="button" class="ed-clear">Снять время</button>
        </details>
        ${event?'':`<details class="ed-conditions" hidden>
          <summary>Условия поручения</summary>
          <label>Ожидаемый результат<textarea name="expected" placeholder="По умолчанию — критерии готовности">${esc(t.expected)}</textarea></label>
          <label>Ограничения<textarea name="restrictions">${esc(t.restrictions)}</textarea></label>
          <small>Проверяете вы. Разрешённые материалы укажите в разделе «Ссылки».</small>
          <label class="ed-criteria">Критерии готовности · обязательно
            <textarea name="criteria" rows="2" placeholder="Как проверить результат?">${esc(t.criteria)}</textarea>
          </label>
        </details>
        <details ${t.description?"open":""}><summary>Описание · Markdown</summary>
          <textarea name="description" rows="2" placeholder="Описание или ожидаемый результат…" aria-label="Описание">${esc(t.description)}</textarea>
          <div class="ed-md"></div>
        </details>
        <details><summary>Чек-лист <span class="ed-progress" aria-live="polite"></span></summary>
          <div class="ed-items"></div>
          <button type="button" class="ed-add">${icon('plus',15)} Добавить пункт</button>
        </details>
        <details><summary>Дедлайн <span class="ed-due"></span></summary>
          <input name="due" type="date" aria-label="Дедлайн" value="${esc(t.due)}">
        </details>
        ${repeatFields(t)}
        <details><summary>Ссылки</summary>
          ${creating?'':`<label class="ed-criteria">Прямая ссылка · в текущей сессии
            <input readonly value="${esc(location.href.split('#')[0])}#task=${esc(t.id)}" class="ed-url"></label>
            <button type="button" class="ed-add ed-copy">Скопировать ссылку</button>`}
          <label class="ed-criteria">Материалы · по одному адресу в строке
          <textarea name="links" rows="2" placeholder="https://…">${esc((t.links||[]).join('\n'))}</textarea></label>
          <div class="ed-links"></div>
        </details>
        <details><summary>Комментарии и история <small>${(t.history?.length||0)+(t.events?.length||0)||''}</small></summary>
          <textarea name="comment" rows="2" placeholder="Добавить комментарий при сохранении…" aria-label="Комментарий"></textarea>
          <div class="ed-feed">${activity(t)}</div>
        </details>`}
        <div class="ed-error" role="alert"></div>
        <footer><button type="button" class="secondary ed-back">Отмена</button>
          <button type="submit" class="primary">${creating?'Создать':'Сохранить'}</button>
        </footer>
      </form>`);
    const form=host.querySelector('form');
    const field=form.elements;
    const one=selector=>host.querySelector(selector);
    const expand=one('.ed-expand');
    expand.onclick=()=>{
      const wide=dlg.classList.toggle('expanded');
      expand.setAttribute('aria-pressed',String(wide));
      expand.title=wide?'Свернуть':'Развернуть';
      expand.setAttribute('aria-label',expand.title);
    };
    const items=one('.ed-items');
    function progress() {
      const total=items.children.length;
      one('.ed-progress').textContent=total?items.querySelectorAll(':checked').length+' из '+total:'';
    }
    function addItem(item={text:'',done:false}) {
      const line=document.createElement('div');
      line.className='ed-item';
      line.innerHTML=`<input type="checkbox" aria-label="Пункт выполнен" ${item.done?'checked':''}>
        <input type="text" aria-label="Текст пункта" value="${esc(item.text)}" placeholder="Новый пункт">
        <button type="button" class="ib" aria-label="Удалить пункт">${icon('x',15)}</button>`;
      line.querySelector('button').onclick=()=>{
        const next=line.nextElementSibling||line.previousElementSibling;
        dirty();
        line.remove();
        progress();
        (next?.querySelector('input[type=text]')||one('.ed-add')).focus();
      };
      const input=line.children[1];
      input.onkeydown=e=>{
        if(e.key==='Enter'&&!e.isComposing){
          e.preventDefault();
          if(input.value.trim()) addItem().focus();
        }
      };
      items.append(line);
      progress();
      return input;
    }
    if(items) items.onchange=progress;
    if(items) one('.ed-add').onclick=()=>{dirty();addItem().focus()};
    if(items) (draft?.sub||t.sub).forEach(addItem);

    const checklist=()=>items?[...items.children].map(line=>({text:line.children[1].value,done:line.children[0].checked})):[];
    const sections=[...form.querySelectorAll('details')];
    const dirty=()=>{
      form.dataset.dirty='true';
      one('.ed-error').textContent='';
      one('[aria-invalid=true]')?.removeAttribute('aria-invalid');
    };
    function fillSections(project,selected=''){
      const names=window.projectSections?.(project)||[];
      field.section.innerHTML=options([['','Без раздела'],...names.map(n=>[n,n])],selected);
      field.section.parentElement.hidden=!names.length;
    }
    if(!event) {
      fillSections(!stale&&draft?draft.values.project:t.project,t.section);
      field.project.onchange=()=>{fillSections(field.project.value);update()};
      const preview=()=>{
        one('.ed-md').innerHTML=markdown(field.description.value);
        one('.ed-links').innerHTML=field.links.value.split('\n').map(s=>s.trim()).filter(safeLink).map(s=>link(s)).join('<br>');
      };
      field.description.oninput=field.links.oninput=preview;
      if(!creating) one('.ed-copy').onclick=async()=>{
        const input=one('.ed-url');
        try {await navigator.clipboard.writeText(input.value);toast('Ссылка скопирована')}
        catch {input.select();toast('Скопируйте выделенную ссылку')}
      };
      if(one('.ed-skip')) one('.ed-skip').onclick=()=>{
        if(form.dataset.dirty) return error('Сохраните или отмените правки перед пропуском.');
        askAction('Пропустить эту задачу и сохранить её в архиве?','Пропустить',()=>{
          if(!allowed()||!active(t)||t.agent||t.done||!latest(t)) return;
          t.archived=true;
          t.skipped=true;
          recordTaskChange(t,'Экземпляр пропущен');
          advance(t);
          closeModal();render();toast('Экземпляр в архиве');
        });
      };
    }
    if(draft) {
      for(const [k,v] of Object.entries(draft.values)) if(!stale||['title','description'].includes(k)){
        if(k.startsWith('weekday')) field[k].checked=v;
        else field[k].value=v;
      }
      sections.forEach((section,i)=>section.open=draft.open[i]);
      dirty();
    }
    if(!event) field.description.oninput();
    const agentName=()=>field.agent?.value||'';
    let timeOwner=stale?t.agent:draft?.timeOwner??t.agent;
    const update=()=>{
      const agent=agentName(), timed=Boolean(field.time.value);
      const choose=timed&&agent!==timeOwner;
      one('.ed-choice').hidden=!choose;
      field.decision.required=choose;
      field.decision.options[1].textContent=agent?'Резерв проверки · '+agent:'Оставить для моей работы';
      field.day.required=event||timed;
      field.duration.disabled=!timed;
      field.duration.parentElement.hidden=!timed;
      one('.ed-caption').textContent=(agent?'Резерв проверки':'Время')+(timed?' · '+field.time.value+' · '+field.duration.value+' мин':'');
      one('.ed-clear').hidden=event||!timed;
      if(!event){
        one('.ed-conditions').hidden=!agent;
        if(field.personalStatus){
          field.personalStatus.parentElement.hidden=!!agent;
          field.blockedReason.parentElement.hidden=!!agent||field.personalStatus.value!=='blocked';
        }
        if(field.frequency){
          const freq=field.frequency.value;
          one('.ed-frequency').textContent=frequencies.find(([k])=>k===freq&&k)?.[1]||'';
          one('.ed-rule').hidden=!!field.scope&&field.scope.value!=='future';
          one('.ed-pattern').hidden=!freq;
          one('.ed-week').hidden=freq!=='weekly';
          field.monthDay.parentElement.hidden=field.monthDay.disabled=freq!=='monthly'||one('.ed-rule').hidden;
        }
        field.criteria.required=!!agent;
        field.project.required=!!agent;
        one('.ed-due').textContent=field.due.value.split('-').reverse().join('.');
        if(one('.ed-done')) one('.ed-done').disabled=!!agent;
      }
    };
    for(const input of [field.personalStatus,field.frequency,field.scope]) if(input) input.onchange=update;
    if(field.day) field.day.onchange=()=>{
      if(field.startDate&&!t.rule&&field.day.value&&!field.frequency.value){
        field.startDate.value=field.day.value;
        field.monthDay.value=Number(field.day.value.slice(-2));
        for(let i=1;i<=7;i++) field['weekday'+i].checked=i===isoDay(field.day.value);
      }
    };
    if(field.agent) field.agent.onchange=()=>{
      if(!field.time.value) timeOwner=agentName();
      field.decision.value='';
      one('.ed-conditions').open=!!agentName()&&!field.criteria.value;
      update();
    };
    field.time.oninput=()=>{
      if(field.time.value&&!field.day.value) field.day.value=S.day;
      if(!field.time.value) timeOwner=agentName();
      update();
    };
    const clearTime=()=>{
      dirty();field.time.value='';field.decision.value='';timeOwner=agentName();update();
    };
    one('.ed-clear').onclick=clearTime;
    field.decision.onchange=()=>{if(field.decision.value==='clear') clearTime()};
    field.duration.oninput=update;
    if(field.due) field.due.oninput=update;
    update();
    window.closeTaskEditor=()=>{
      if(form.dataset.dirty){
        drafts.set(key,{signature,values:{...Object.fromEntries(new FormData(form)),...Object.fromEntries([...form.querySelectorAll('.ed-week input')].map(x=>[x.name,x.checked]))},sub:checklist(),timeOwner,open:sections.map(section=>section.open)});
        closeModal();toast('Черновик сохранён до перезагрузки');
      }else closeModal();
    };
    one('.ed-back').onclick=()=>{
      const discard=()=>{drafts.delete(key);if(!creating&&t.agent) openAssignment(t.id);else closeModal()};
      if(form.dataset.dirty) askAction('Удалить черновик и потерять изменения?','Удалить',discard);
      else discard();
    };
    const error=(message,input)=>{
      one('.ed-error').textContent=message;
      input?.setAttribute('aria-invalid','true');
      const detail=input?.closest('details');
      if(detail) detail.open=true;
      input?.focus();
    };
    form.addEventListener('invalid',e=>{
      const section=e.target.closest('details');
      if(section) section.open=true;
    },true);
    form.oninput=dirty;
    let completing=false,confirmedMove=false;
    if(one('.ed-done')) one('.ed-done').onclick=e=>{
      e.preventDefault();
      completing=true;
      form.requestSubmit();
      completing=false;
    };
    form.onsubmit=e=>{
      e.preventDefault();
      if(!allowed()) return error('Нет связи. Изменения не сохранены.');
      const title=field.title.value.trim(), agent=agentName(), criteria=field.criteria?.value.trim();
      let day=field.day.value;
      let time=field.time.value?mins(field.time.value):null;const duration=time==null?t.duration:+field.duration.value;
      if(!title) return error('Введите название',field.title);
      if(agent&&!criteria) {one('.ed-conditions').open=true;return error('Опишите критерии готовности',field.criteria)}
      if(agent&&!field.project.value) return error('Для поручения выберите проект',field.project);
      if(agent&&(agent!==t.agent||field.project.value!==t.project)&&!(window.canAssign||agentEnabled)(agent,field.project.value))
        return error(window.assignmentBlock?.(agent,field.project.value)||'У агента нет доступа. Выберите другого исполнителя.',field.agent);
      if(time!=null&&(!day||time+duration>1440)) {one('.ed-plan').open=true;return error('Выберите интервал в пределах одного дня',field.time)}
      const sub=checklist().map(item=>({...item,text:item.text.trim()})).filter(item=>item.text);
      const patch=event?{title}:{title,agent,criteria:agent?criteria:'',project:field.project.value,sub,
        description:field.description.value.trim(),priority:+field.priority.value,due:field.due.value};
      if(!event){
        patch.section=field.section.value;
        patch.expected=agent?(field.expected.value.trim()||criteria):'';
        patch.restrictions=agent?field.restrictions.value.trim():'';
        patch.links=field.links.value.split('\n').map(s=>s.trim()).filter(Boolean);
        if(patch.links.length>50||patch.links.some(url=>!safeLink(url))) return error('Укажите до 50 ссылок HTTP или HTTPS без логина и пароля.',field.links);
        patch.personalStatus=agent?'planned':field.personalStatus?.value||t.personalStatus||'planned';
        patch.blockedReason=patch.personalStatus==='blocked'?field.blockedReason?.value.trim()||t.blockedReason:'';
        if(patch.personalStatus==='blocked'&&!field.blockedReason?.value.trim()&&!t.done) return error('Укажите причину блокировки',field.blockedReason);
        if(patch.personalStatus==='cancelled'){
          if(completing) return error('Чтобы завершить задачу, сначала откройте её заново.',field.personalStatus);
          time=null;
        }
        if(field.scope?.value==='stop') patch.rule=null;
        if(field.frequency?.value&&(!t.rule||field.scope.value==='future')){
          if(!t.rule&&(agent||time!=null||patch.personalStatus!=='planned'))
            return error('Начать серию можно для запланированной личной задачи без точного времени.',field.frequency);
          const start=field.startDate.value;
          if(!start||start.length!==10) return error('Выберите дату начала',field.startDate);
          const rule={frequency:field.frequency.value,end:field.endDate.value,monthDay:+field.monthDay.value,
            weekdays:[1,2,3,4,5,6,7].filter(i=>field['weekday'+i].checked),
            template:{title,description:patch.description,priority:patch.priority,links:patch.links,project:patch.project,section:patch.section,sub:sub.map(x=>({...x,done:false}))}};
          if(rule.frequency==='weekly'&&!rule.weekdays.length) return error('Выберите дни недели',field.weekday1);
          if(rule.frequency==='monthly'&&!rule.monthDay) return error('Выберите число месяца',field.monthDay);
          const first=nextDate(rule,start,true);
          if(!first) return error('В этом периоде нет подходящих дат',field.endDate);
          if(!t.rule){
            if(day&&day!==first) return error('Первая дата серии — '+stamp(first,true)+'. Измените или очистите дату задачи.',field.day);
            day=first;patch.seriesId=t.id;patch.occurrence=day;
          }
          patch.rule=rule;
        }
        if(t.parentId&&findTask(t.parentId)?.project!==patch.project)return error('Проект подзадачи должен совпадать с проектом родителя.',field.project)
        if(!creating&&patch.project!==t.project&&window.moveTreePreview){
          const check=moveTreePreview(t,patch.project);
          if(check.error) return error(check.error,field.project);
          if(check.message&&!confirmedMove){
            const finish=completing;
            return askAction(check.message,'Переместить',()=>{
              confirmedMove=true;completing=finish;form.requestSubmit();confirmedMove=completing=false;
            });
          }
        }
      }
      if(agent!==t.agent) {
        Object.assign(patch,{stage:agent?'assigned':'',question:'',answer:'',feedback:null,proposal:null,
          optionalQuestion:false,progress:'',questionId:0,contextRevision:null,contextProject:null,version:0,wait:'',decisionDue:'',reason:'',review:false});
        if(t.events) {
          const attempt=t.attempt+(agent?1:0);
          const event={author:'Вы',attempt,text:agent?'Назначение · '+agent:'Продолжить самому',
            at:ownerClock()};
          Object.assign(patch,{attempt,events:[...t.events,event]});
        }
      }
      const schedule=time!=null&&(creating||time!==t.time||day!==t.day||duration!==t.duration||agent!==t.agent);
      if(t.rebind&&(agent!==t.agent||time!==t.time||day!==t.day||duration!==t.duration))patch.rebind=false;
      if(!schedule) Object.assign(patch,{day,time,duration,review:Boolean(agent&&time!=null)});
      if(time!==t.time||day!==t.day||duration!==t.duration) patch.proposal=null;
      const before={...t};
      Object.assign(t,patch);
      if(schedule&&agent!==before.agent) t.time=null;
      if(creating) { t.time=null; S.tasks.unshift(t); }
      if(schedule&&!scheduleTask(t.id,day,time,duration)){
        one('.ed-plan').open=true;
        if(creating) S.tasks.shift();
        for(const key of Object.keys(patch)) if(!(key in before)) delete t[key];
        Object.assign(t,before);
        return error('Интервал не назначен. Выберите другое время.',field.time);
      }
      if(!event) {
        if(!creating&&before.project!==t.project){
          for(const child of descendantsOf(t)){
            child.project=t.project;child.section='';recordTaskChange(child,'Перенос вместе с родителем')
          }
        }
        if(!before.rule&&t.rule)advance(t)
        if(creating) recordTaskChange(t,'Задача создана');
        else if(Object.keys(patch).some(k=>JSON.stringify(before[k])!==JSON.stringify(t[k]))) recordTaskChange(t,'Изменения сохранены · '+(agent||personalLabel(t)));
        if(field.comment.value.trim()) recordTaskChange(t,field.comment.value.trim(),'Вы',true);
      }
      render();
      if(!schedule) {
        if(!completing) toast(creating?'Задача добавлена':'Изменения сохранены');
      }
      drafts.delete(key);
      if(completing){closeModal();completeTask(t.id)}
      else if(agent) openAssignment(t.id);
      else closeModal();
    };
  }
  window.editTask=id=>{
    const t=findTask(id);
    if(t&&active(t)) showEditor(t,false);
  };
  window.quickAdd=(day=page==='today'||page==='calendar'?S.day:'',time=null,duration=30,kind='task',parentId='')=>{
    const projectName=kind==='event'?'':findTask(parentId)?.project??(page==='project'?project:'');
    showEditor(task('',projectName,day,time,duration,{kind,parentId}),true);
  };
})();
