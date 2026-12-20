(() => {
  const HOUR = 80;
  const roster = () => window.agentNames?.()||['Мира','Лев'];
  const lanes = new Set();
  let solo = '', week = false, scrollTop = HOUR * 8.5, scrollLeft = 0;
  const date = day => new Date(day + 'T12:00:00Z');
  const shift = (day, offset) => new Date(+date(day) + offset * 86400000).toISOString().slice(0, 10);
  const label = (day, month = 'long') => date(day).toLocaleDateString('ru-RU', {day:'numeric', month, timeZone:'UTC'});
  const clock = t => [Math.floor(t / 60), t % 60].map(n => String(n).padStart(2, '0')).join(':');
  const span = (t, duration) => clock(t) + '–' + clock(t + duration);
  const elapsed = t => [t >= 60 && Math.floor(t/60) + ' ч', t%60 && t%60 + ' мин'].filter(Boolean).join(' ');
  const valid = task => !task.deleted && !task.archived;
  const available = t => valid(t) && !t.done && t.personalStatus!=='cancelled' && !(t.agent && ['rejected','refused','failed','cancelled','completed'].includes(t.stage));
  const personal = t => !t.agent && t.kind !== 'event';
  const plan = day => S.tasks.filter(t => valid(t) && t.day === day && t.time != null && (!t.agent || t.review))
    .sort((a,b) => a.time - b.time);
  const overlaps = (a,b) => a.time < b.time + b.duration && b.time < a.time + a.duration;
  function gaps(day) {
    const slots = [];
    for(const [start,end] of workRanges(day)){
      let cursor=start;
      for(const t of plan(day)){
        if(t.time>=end)break;
        if(cursor<t.time)slots.push([cursor,t.time-cursor]);
        cursor=Math.max(cursor,t.time+t.duration);
      }
      if(cursor<end)slots.push([cursor,end-cursor]);
    }
    return slots;
  }
  window.calendarWeek = value => {
    solo = '';
    if (week !== !!value) scrollLeft = 0;
    week = !!value;
  };
  window.selectCalendarDay = day => {
    S.day = day;
    window.calendarWeek(false);
    scrollLeft = 0;
    render();
  };
  window.openAgentCalendar = name => {
    if (!roster().includes(name)) return;
    go('calendar');
    window.calendarWeek(false);
    solo = name;
    S.day = TODAY;
    scrollTop = HOUR * 8;
    render();
  };
  window.scheduleTask = (id, day, time, duration) => {
    if (!allowed()) return false;
    const task = S.tasks.find(t => t.id === id && valid(t));
    if (!task || !available(task)) {
      toast('Задача недоступна для планирования');
      return false;
    }
    if (!day || !Number.isInteger(time) || time < 0 || !Number.isInteger(duration) || duration <= 0 || time + duration > 1440) {
      toast('Выберите интервал в пределах одного дня');
      return false;
    }
    const busy = plan(day).find(t => t.id !== id && overlaps(t, {time,duration}));
    if (busy && !confirm('Время занято · ' + span(busy.time,busy.duration) + ' · ' + busy.title + '\nЗапланировать с пересечением?')) {
      return false;
    }
    const previous = {day:task.day, time:task.time, duration:task.duration, review:task.review,rebind:task.rebind};
    if (task.proposal) previous.proposal = task.proposal;
    const {agent, stage, attempt, version} = task;
    const before = S.day, oldTop = scrollTop;
    const undoTrail=window.recordTaskChange?.(task,'План · '+label(day)+' · '+span(time,duration));
    Object.assign(task, {day, time, duration});
    if (task.agent) { task.review = true; task.rebind = false; }
    if (task.review) delete task.proposal;
    S.day = day;
    scrollTop = Math.max(0, (time / 60 - 1.5) * HOUR);
    render();
    toast('Запланировано на ' + label(day) + ' · ' + span(time,duration), () => {
      if (!allowed()) return;
      if (!S.tasks.includes(task) || !valid(task) || task.done || task.agent !== agent || task.stage !== stage ||
          task.attempt !== attempt || task.version !== version || task.proposal ||
          task.day !== day || task.time !== time || task.duration !== duration) {
        toast('Задача изменилась. Отмена недоступна.');
        return;
      }
      if (task.kind === 'event' && previous.time == null) S.tasks.splice(S.tasks.indexOf(task),1);
      else Object.assign(task,previous);
      undoTrail?.(); S.day = before;
      scrollTop = oldTop;
      render();
    });
    return true;
  };

  function demo(day, agent) {
    if (day !== TODAY) return [];
    const source = S.tasks.find(t => available(t) && t.agent === agent && ['question','working','review','waiting'].includes(t.stage));
    if (!source) return [];
    return [{ ...source, time: (agent === 'Мира' ? 510 : 600)+zoneDelta(), duration: agent === 'Мира' ? 150 : 120, review:false }];
  }

  function checkbox(t) {
    if (!personal(t)) return '';
    return `<button role="checkbox" aria-checked="${!!t.done}" aria-label="${t.done?'Вернуть в работу':'Завершить'} · ${esc(t.title)}" class="cal-check" data-do="complete"><i>${t.done?icon('check',13):''}</i></button>`;
  }

  function interval(t, agent, conflict) {
    const kind = agent ? 'agent' : t.review ? 'review' : personal(t) ? 'task' : 'meeting';
    const type = agent || (t.review ? (t.rebind ? 'Прежний резерв' : t.stage === 'review' ? 'Проверка' : 'Резерв проверки')
      : personal(t) ? 'Задача' : 'Событие');
    const range = span(t.time,t.duration);
    const status = [conflict && 'Пересечение', t.done && 'Завершено', type].filter(Boolean).join(' · ');
    const description = esc([t.title,range,status].join(' · '));
    const title = esc((conflict ? '⚠ ' : '') + t.title);
    return {kind, description, title, range, status};
  }

  function events(items, agent) {
    // Pack overlaps into adjacent columns while preserving the original intervals.
    const groups = [];
    for (const t of items) {
      let group = groups.at(-1);
      if (!group || group.end <= t.time) {
        group = {ends:[], events:[], end:0};
        groups.push(group);
      }
      let index = group.ends.findIndex(end => end <= t.time);
      if (index < 0) index = group.ends.length;
      group.ends[index] = t.time + t.duration;
      group.end = Math.max(group.end, group.ends[index]);
      group.events.push({t,index});
    }
    return groups.map(({ends,events}) => events.map(({t,index}) => {
      const conflict = ends.length > 1;
      const {kind, description, title, range, status} = interval(t,agent,conflict);
      const width = 100 / ends.length;
      return `<div class="cal-event cal-kind-${kind} ${t.done?'cal-done':''} ${conflict?'cal-conflict':''} ${t.duration<45?'cal-short':''} ${t.duration<30?'cal-mini':''}"
        style="top:${t.time * HOUR / 60 + 1}px;height:${Math.max(18,t.duration * HOUR / 60 - 3)}px;left:calc(${index*width}% + 3px);width:calc(${width}% - 6px)"
        data-id="${esc(t.id)}" draggable="${!agent && available(t)}">
        ${checkbox(t)}
        <button class="cal-open" data-do="open" title="${description}" aria-label="${description}">
          <strong>${title}</strong>
          <span class="cal-meta"><small>${range}</small><span>${status}</span></span>
        </button>
        ${agent || (t.done && !personal(t))?'':`<button class="cal-more cal-button" aria-label="Действия с интервалом" data-do="actions">${icon('more',16)}</button>`}
        ${!agent && available(t)?'<button class="cal-resize" draggable="false" title="Изменить длительность" aria-label="Изменить длительность" data-do="move"></button>':''}
      </div>`;
    }).join('')).join('');
  }

  function column(day, agent) {
    return `<div class="cal-col ${agent?'cal-agent':'cal-owner'}" data-day="${day}">
      ${agent?'':`<div class="cal-ghost"></div>`}
      ${day===TODAY?`<div class="cal-now" style="top:${nowMinutes()*HOUR/60}px" title="${clock(nowMinutes())}"></div>`:''}
      ${events(agent ? demo(day,agent) : plan(day),agent)}
    </div>`;
  }

  const btn = (act, content, title = '', cls = '') => `<button class="cal-button ${cls}" data-do="${act}" ${title?`title="${title}" aria-label="${title}"`:''}>${content}</button>`;
  function closeMenu() {
    document.querySelectorAll('.cal-panel .cal-pop').forEach(p => p.remove());
    document.querySelectorAll('.cal-panel [aria-expanded=true]').forEach(b => b.setAttribute('aria-expanded','false'));
  }
  document.addEventListener('pointerdown', e => {
    if (!e.target.closest('.cal-panel .cal-pop, .cal-panel [aria-expanded=true]')) closeMenu();
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const trigger = document.querySelector('.cal-panel [aria-expanded=true]');
    if (!trigger) return;
    closeMenu();
    trigger.focus({preventScroll:true});
  });
  function menu(root, anchor, html) {
    const pop = document.createElement('div');
    pop.className = 'cal-pop';
    pop.innerHTML = html;
    root.append(pop);
    const panel = root.getBoundingClientRect();
    const box = anchor.getBoundingClientRect();
    const top = box.bottom - panel.top + 4;
    pop.style.left = Math.max(6, Math.min(box.left - panel.left, panel.width - pop.offsetWidth - 6)) + 'px';
    pop.style.top = Math.max(5, Math.min(top, panel.height - pop.offsetHeight - 6)) + 'px';
    anchor.setAttribute('aria-expanded','true');
    pop.querySelector('button')?.focus({preventScroll:true});
  }
  function choose(root, anchor, day, time, duration) {
    closeMenu();
    const free = plan(day).find(t => t.time > time);
    duration = Math.min(duration, (free?.time ?? 1440) - time);
    const options = S.tasks.filter(t => valid(t) && !t.done && t.personalStatus!=='cancelled' && personal(t) && t.time == null)
      .sort((a,b) => Number(b.day === day) - Number(a.day === day));
    menu(root, anchor, `<div data-day="${day}" data-time="${time}" data-duration="${duration}">
      <div class="cal-caption">${label(day)} · ${span(time,duration)}</div>
      ${btn('new',icon('plus')+'Новая задача')}
      ${btn('event',icon('calendar')+'Новое событие')}
      ${options.length ? '<div class="cal-caption">Выбрать задачу</div>':''}
      ${options.map(t=>`<div data-id="${esc(t.id)}">${btn('assign',esc(t.title)+'<small>'+elapsed(t.duration||30)+'</small>')}</div>`).join('')}
    </div>`);
  }
  function dayHeading(day) {
    const weekday = date(day).toLocaleDateString('ru-RU',{ weekday:'short', timeZone:'UTC' });
    const indicators = [...lanes].filter(a=>demo(day,a).length).map(a=>
      `<i class="cal-dot cal-kind-agent" title="${esc(a)}" aria-label="${esc(a)}">${esc(a[0])}</i>`).join('');
    return `<button class="cal-head ${day===S.day?'cal-selected':''}" aria-pressed="${day===S.day}" data-day="${day}" data-do="select" title="Открыть день · ${label(day)}">
      ${weekday} ${date(day).getUTCDate()} ${indicators}</button>`;
  }
  function agendaDay(day) {
    const items = plan(day);
    return `<div class="cal-agenda-day" data-day="${day}">${dayHeading(day)}
      ${items.map(t=>{
        const {kind, description, title, range, status} = interval(t,'',items.some(x=>x!==t && overlaps(x,t)));
        return `<div class="cal-kind-${kind}" data-id="${esc(t.id)}">${checkbox(t)}
          <button data-do="open" class="${t.done?'cal-done':''}" aria-label="${description}">
            <strong>${title}</strong><span class="cal-meta"><small>${range}</small><span>${status}</span></span>
          </button>
          ${available(t)?btn('actions',icon('more',16),'Действия с интервалом'):''}
        </div>`;
      }).join('')}
      ${btn('select',icon('plus',14)+(items.length?'Открыть день':'Свободно · открыть день'))}
    </div>`;
  }
  window.renderCalendar = host => {
    const start = week ? shift(S.day, -(date(S.day).getUTCDay()+7-preferences.weekStart)%7) : S.day;
    const days = Array.from({length:week?7:1}, (_,i)=>shift(start,i));
    const tracks = week ? [''] : solo ? [solo] : ['', ...lanes];
    const slots = gaps(S.day);
    const total = slots.reduce((sum,[,n])=>sum+n,0);
    const heading = week ? label(start,'short')+' – '+label(days[6],'short') : label(S.day);
    const count = days.length * tracks.length;
    const weekday = date(S.day).toLocaleDateString('ru-RU',{ weekday:'short', timeZone:'UTC' });
    host.innerHTML = `<section class="cal-panel" aria-label="Расписание" style="--cal-hour:${HOUR}px;--cal-count:${count}">
      <div class="cal-bar">
        ${btn('prev',icon('chevron-left',16),'Назад','cal-arrow')}
        <label class="cal-date">${heading}${week?'':`<span>, ${weekday}</span>`} ${icon('chevron-down',13)}
          <input type="date" aria-label="Выбрать дату" value="${S.day}" min="0001-01-08" max="9999-12-24">
        </label>
        ${btn('next',icon('chevron-right',16),'Вперёд','cal-arrow')}
        ${btn('today','Сегодня','Сегодня','cal-today')}
        <div class="cal-mode cal-push" role="group" aria-label="Период">
          <button class="cal-button" data-do="day" aria-pressed="${!week}">День</button>
          <button class="cal-button" data-do="week" aria-pressed="${week}">Неделя</button>
        </div>
      </div>
      <div class="cal-controls">
        ${solo ? `<strong>${esc(solo)} · расписание</strong>${btn('day','Мой календарь','','cal-push')}` : `
        ${btn('free',icon('clock',15)+(week?label(S.day,'short')+' · ':'Свободно ')+(elapsed(total)||'0 ч')+icon('chevron-down',13))}
        ${btn('lanes',icon('users',16)+'Агенты'+(lanes.size?' · '+lanes.size:'')+icon('chevron-down',13),'','cal-push')}`}
      </div>
      <div class="cal-scroll ${week?'cal-week':''}">
        ${week?`<div class="cal-agenda">${days.map(agendaDay).join('')}</div>`:''}
        <div class="cal-grid">
        ${count>1 ? '<div class="cal-head"></div>'+(week?days.map(dayHeading):tracks.map(a=>`<div class="cal-head">${esc(a||'Я')}</div>`)).join(''):''}
        <div class="cal-hours">${Array.from({length:23},(_,i)=>`<span style="top:${(i+1)*HOUR}px">${clock((i+1)*60)}</span>`).join('')}</div>
        ${days.map(day=>tracks.map(agent=>column(day,agent)).join('')).join('')}
      </div></div>
    </section>`;
    const root = host.firstElementChild;
    const area = root.querySelector('.cal-scroll');
    const picker = root.querySelector('input[type=date]');
    picker.onchange = () => {
      if (!picker.value || !picker.validity.valid) { picker.value = S.day; return; }
      S.day = picker.value;
      render();
    };
    const agenda = area.querySelector('.cal-agenda');
    area.scrollTop = agenda?.offsetHeight ? 0 : scrollTop;
    area.scrollLeft = scrollLeft;
    area.onscroll = () => {
      if (!area.isConnected || !area.clientHeight) return;
      if (!agenda?.offsetHeight) scrollTop = area.scrollTop;
      scrollLeft = area.scrollLeft;
      closeMenu();
    };
    function preview(e) {
      const col = e.target.closest('.cal-owner');
      if (!col) return;
      const ghost = col.querySelector('.cal-ghost');
      const time = Math.max(0, Math.min(1410,Math.floor((e.clientY-col.getBoundingClientRect().top)/HOUR*2)*30));
      ghost.style.top = time * HOUR/60 + 'px';
      ghost.textContent = '+  ' + clock(time);
      return {col,ghost,time};
    }
    area.onmousemove = preview;
    area.onpointerdown = e => {
      const handle = e.target.closest('.cal-resize');
      if (!handle || e.button !== 0) return;
      const block = handle.closest('.cal-event');
      const task = findTask(block.dataset.id);
      const range = block.querySelector('small');
      const original = range.textContent, height = block.style.height;
      const start = e.clientY, duration = task.duration;
      let next = duration;
      handle.setPointerCapture(e.pointerId);
      block.draggable = false;
      handle.onpointermove = move => {
        const steps = Math.round((move.clientY-start)*4/HOUR);
        next = steps ? Math.min(1440-task.time,Math.max(15,duration+steps*15)) : duration;
        block.style.height = Math.max(18,next*HOUR/60-3)+'px';
        range.textContent = span(task.time,next);
        block.dataset.preview = range.textContent;
      };
      handle.onlostpointercapture = () => {
        handle.onpointermove = null;
        delete block.dataset.preview;
        block.draggable = true;
        block.style.height = height;
        range.textContent = original;
      };
      handle.onpointerup = () => {
        if (next === duration) return;
        handle.onclick = click => click.stopPropagation();
        setTimeout(()=>handle.onclick = null,0);
        window.scheduleTask(task.id,task.day,task.time,next);
      };
    };
    area.ondragstart = e => {
      const block = e.target.closest('[draggable=true]');
      if (block) e.dataTransfer.setData('text/plain',block.dataset.id);
    };
    area.ondragover = e => {
      const slot = preview(e);
      if (slot) {
        e.preventDefault();
        slot.ghost.classList.add('cal-drop');
      }
    };
    area.ondragleave = e => {
      const col = e.target.closest('.cal-owner');
      if (col && !col.contains(e.relatedTarget)) col.querySelector('.cal-ghost').classList.remove('cal-drop');
    };
    area.ondrop = e => {
      e.preventDefault();
      const slot = preview(e);
      if (!slot) return;
      slot.ghost.classList.remove('cal-drop');
      const t = S.tasks.find(t=>t.id===e.dataTransfer.getData('text/plain'));
      if (t) window.scheduleTask(t.id,slot.col.dataset.day,slot.time,t.duration||30);
    };
    root.onclick = e => {
      const anchor = e.target.closest('[data-do]');
      if (!anchor) {
        if (e.target.matches('.cal-owner')) {
          const {col,ghost,time} = preview(e);
          choose(root,ghost,col.dataset.day,time,30);
        }
        return;
      }
      const expanded = anchor.getAttribute('aria-expanded') === 'true';
      const action = anchor.dataset.do;
      const id = anchor.closest('[data-id]')?.dataset.id;
      const {day,time,duration} = anchor.closest('[data-day]')?.dataset || {};
      closeMenu();
      if (expanded) return;
      if(/^agent[0-9]+$/.test(action)){
        const agent=roster()[Number(action.slice(5))];
        if(lanes.has(agent))lanes.delete(agent);
        else if(lanes.size<2)lanes.add(agent);
        else return toast('Скрыть одну из двух дорожек можно в меню «Агенты»');
        render();return;
      }
      switch (action) {
        case 'day': case 'week': window.calendarWeek(action==='week'); break;
        case 'prev': case 'next':
          S.day = shift(S.day,(action==='prev'?-1:1)*(week?7:1)); break;
        case 'select': return window.selectCalendarDay(day);
        case 'today': S.day = TODAY; scrollTop = HOUR*8.5; scrollLeft = 0; break;
        case 'lanes':
          return menu(root,anchor,'<div class="cal-caption">'+(week?'Индикаторы занятости · дорожки видны в дне':'Дорожки агентов')+'</div>'+roster().map((a,i)=>btn('agent'+i,esc(a)+(lanes.has(a)?icon('check'):'') )).join(''));
        case 'free':
          return menu(root,anchor,`<div class="cal-caption">${label(S.day)} · ${workLabel(S.day)}</div>`+
            (slots.map(([t,d],i)=>btn('slot'+i,span(t,d)+'<small>'+elapsed(d)+'</small>')).join('') || '<div class="cal-caption">Всё время занято</div>'));
        case 'actions': {
          const t = findTask(id);
          return menu(root,anchor,`<div data-id="${esc(id)}">
            ${personal(t)?btn('complete',icon('check')+(t.done?'Вернуть в работу':'Завершить задачу')):''}
            ${available(t)?btn('move',icon('clock')+'Время и длительность')+(t.kind==='event'?btn('deleteEvent',icon('trash')+'Удалить событие'):btn('remove',icon('x')+'Освободить время')):''}
          </div>`);
        }
        case 'complete': return completeTask(id,false,anchor.isConnected ? anchor : [...root.querySelectorAll('.cal-check')].find(b=>b.offsetWidth && b.closest('[data-id]').dataset.id===id));
        case 'event': return quickAdd(day,+time,+duration,'event');
        case 'move': return showTime(id);
        case 'deleteEvent': return moveAway(id,true);
        case 'remove': return unschedule(id);
        case 'open': return openTask(id);
        case 'new': return quickAdd(day,+time,+duration);
        case 'assign': return window.scheduleTask(id,day,+time,S.tasks.find(t=>t.id===id)?.duration||30);
        default: {
          const [t,d] = slots[+action.slice(4)];
          return choose(root,root.querySelector('[data-do=free]'),S.day,t,Math.min(30,d));
        }
      }
      render();
      const target = action.startsWith('agent') ? 'lanes' : action;
      document.querySelector(`.cal-panel [data-do="${target}"]`)?.focus({preventScroll:true});
    };
  };
})();
