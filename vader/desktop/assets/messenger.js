// 메신저 서랍 (3단계 3d). 대화 서랍과 같은 자리를 쓰고, 하나가 열리면 다른 하나는 닫힌다.
// 받은 글은 HTML 로 넣지 않는다 — textContent 로만. 이 창은 Python 다리가 붙은 창이다.
// 화면이 열려(잠기지 않은) 동안 몇 초마다 받아 온다. 잠기면 api() 가 문(gate.html)으로 보낸다.
// 상대를 바꾸면 epoch 가 오른다 — 늦게 온 답(기록·안전 번호·보내기)은 그 상대의 화면일 때만 쓴다 (codex1 3d P1-2).
// 초안은 상대마다 따로 둔다 — A 에게 쓰던 글이 B 에게 가지 않게 (codex1 3d P1-1).
(()=>{
const box=$('#messenger'),stream=$('#msgStream'),form=$('#msgForm'),input=$('#msgInput'),send=$('#msgSend'),title=$('#msgTitle'),line=$('#msgState'),
 back=$('#msgBack'),avatar=$('#msgAvatar'),more=$('#msgMore'),toggle=$('#msgToggle'),badge=$('#msgBadge');
const ms={state:null,handle:null,error:null,friends:[],groups:[],renaming:null,groupsOpen:false,peer:null,history:[],safety:null,found:null,busy:false,armed:null,epoch:0,
 rooms:[],room:null,making:false,pick:new Set(),membersOpen:false};   // 그룹 채팅방 (2026-11-26) — room 이 있으면 방 대화
const drafts={};
let timer=0,delay=5000,ticks=0,lastPublished='',running=null;
$('#msgClose').innerHTML=icon('close');back.innerHTML=icon('back');send.insertAdjacentHTML('afterbegin',icon('send'));
line.setAttribute('role','status');
// 맨 아래 따라가기 (카톡처럼, 마스터 2026-12-04) — 바닥에 있거나 내가 보내면 최신 글을 보인다. 위로 올려 읽는 중이면 끌어내리지 않고 [새 메시지 ↓].
const jump=document.createElement('button');jump.type='button';jump.className='button msg-jump';jump.dataset.m='jumpEnd';jump.textContent='새 메시지 ↓';jump.hidden=true;form.prepend(jump);
const toEnd=()=>{stream.scrollTop=stream.scrollHeight;};
stream.addEventListener('scroll',()=>{if(!(ms.peer||ms.room))return;ms.follow=stream.scrollHeight-stream.scrollTop-stream.clientHeight<48;if(ms.follow)jump.hidden=true;});
stream.addEventListener('load',e=>{if(e.target.tagName==='IMG'&&ms.follow&&(ms.peer||ms.room))toEnd();},true);   // 늦게 뜬 사진
new ResizeObserver(()=>{if(ms.follow&&(ms.peer||ms.room))toEnd();}).observe(stream);                           // 입력칸·사진 미리보기가 커질 때

// 어디까지 읽었나 — 이 PC·이 계정의 메신저 저장소(코어)에. 화면에 실제로 그린 받은 메시지의 시각까지만 읽음으로 (codex1 3d P2-3).
// 화면 저장소(localStorage)는 앱을 끄면 지워져 다시 켤 때마다 '새 메시지' 로 돌아왔다 (2026-11-09). seen 은 답을 기다리는 동안의 사본.
let seen={};
function loadSeen(){seen={};}
function markShown(peer){
 const at=Math.max(0,...ms.history.filter(m=>!m.outgoing&&m.state==='received').map(m=>m.at));
 if(!at||at<=seenAt(peer))return;seen[peer]=at;api('messenger_seen',{account_id:peer,at}).catch(()=>{});publish();
}
const friend=id=>ms.friends.find(f=>f.account_id===id);
const seenAt=id=>Math.max(seen[id]||0,friend(id)?.seen||0);
const unread=f=>!!f.last&&f.last>Math.max(seen[f.account_id]||0,f.seen||0);
const live=f=>f.state==='accepted'||f.state==='pending';

// 메인 그래프에 알린다 — 친구·상태가 바뀔 때만 다시 그린다. render() 는 포커스를 id 로 되돌린다.
function publish(){
 const fs=ms.friends.filter(live).map(f=>({...f,unread:unread(f)})),n=fs.filter(f=>f.unread||f.state==='pending'&&!f.mine).length+ms.rooms.filter(r=>r.unread||r.state==='invited').length;
 state.msgRooms=ms.rooms.filter(r=>r.state==='joined');
 badge.hidden=!n;badge.textContent=n?String(n):'';toggle.setAttribute('aria-label',n?'메신저 · 확인할 것 '+n+'개':'메신저');
 const next=JSON.stringify([ms.state==='ready',fs,ms.groups,state.msgRooms]);if(next===lastPublished)return;lastPublished=next;
 state.friends=fs;state.msgGroups=ms.groups;state.msgReady=ms.state==='ready';
 if(state.page==='core'&&!document.activeElement?.closest?.('.orbit,.execution-options'))render();
}

function open(show,focus=true){
 if(show)window.VaderChat?.close();
 box.hidden=!show;document.body.classList.toggle('msg-open',show);toggle.setAttribute('aria-expanded',String(show));
 if(show){draw();if(focus)focusHere();if(ms.peer)refreshTalk(ms.epoch);else if(ms.state!=='ready')tick();}
 else if(focus)toggle.focus();
 publish();
}
const focusHere=()=>(ms.peer||ms.room?(input.disabled?stream:input):($('#msgFind')||stream)).focus();
const draftKey=()=>ms.room?'room:'+ms.room:ms.peer;
function leave(){ms.follow=true;ms.lastId=null;ms.todoAt=null;ms.todoDone=null;jump.hidden=true;ms.assist=null;ms.assistSeq=(ms.assistSeq||0)+1;if(ms.shots?.length)dropShots();photoCache.clear();if(draftKey())drafts[draftKey()]=input.value;ms.epoch++;ms.history=[];ms.safety=null;ms.armed=null;}
const roomOf=id=>ms.rooms.find(r=>r.id===id);
async function showRoom(id){
 leave();ms.peer=null;ms.room=id;input.value=drafts['room:'+id]||'';
 const ep=ms.epoch;open(true,false);await refreshTalk(ep);
 if(ep===ms.epoch&&!box.hidden)focusHere();
}
async function show(id){
 leave();ms.room=null;ms.peer=id||null;input.value=id&&drafts[id]||'';
 const ep=ms.epoch;open(true,false);
 if(id)await refreshTalk(ep);
 if(ep===ms.epoch&&!box.hidden)focusHere();
}
// 상태 줄은 [data-raw] — 여기서 한 번만 번역한다. 이름이 낀 문장은 부르는 쪽이 VaderI18n.t 로 만들고 ready=true (codex1 2단계 4차)
function status(text,bad=false,ready=false){line.textContent=ready?text:VaderI18n.word(text);line.classList.toggle('bad',bad);}

// 대화 다시 읽기 — 이 epoch 의 상대일 때만 화면에 쓴다. 읽음은 이 창이 앞에 있을 때만 (다른 앱에서 일하는 중엔 알림만, codex1 회신 2 #3)
const seeing=()=>!document.hidden&&document.hasFocus();
window.addEventListener('focus',()=>{if((ms.peer||ms.room)&&!box.hidden)refreshTalk(ms.epoch);});
async function refreshTalk(ep){
 if(ms.room){const room=ms.room;
  try{const h=await api('messenger_room_history',{room});if(ep!==ms.epoch)return;ms.history=h;draw();
   if(!box.hidden&&seeing()&&h.some(m=>!m.outgoing))api('messenger_room_read',{room}).then(moved=>{if(moved)loadRooms();}).catch(()=>{});}
  catch(e){if(ep===ms.epoch)status(e.message,true);}
  return;}
 const peer=ms.peer;if(!peer)return;
 try{
  const h=await api('messenger_history',{account_id:peer});if(ep!==ms.epoch)return;
  ms.history=h;const f=friend(peer);
  if(f?.ready&&!f.verified&&ms.safety?.peer!==peer){const s=await api('messenger_safety',{account_id:peer});if(ep!==ms.epoch)return;ms.safety={peer,number:s.number};}
  draw();if(!box.hidden&&seeing())markShown(peer);
 }catch(e){if(ep===ms.epoch)status(e.message,true);}
}

// ── 그리기 — 찾기 칸의 글·포커스와 읽던 스크롤 자리는 지킨다 (codex1 3d P2-4) ──
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
function btn(text,m,cls='button ghost',data={}){const b=el('button',cls,text);b.type='button';b.dataset.m=m;Object.assign(b.dataset,data);return b;}
function draw(){
 const f=ms.peer&&friend(ms.peer),r=ms.room&&roomOf(ms.room),view=ms.room?'room:'+ms.room:ms.peer||'list',same=stream.dataset.view===view;
 if(view==='list'&&same&&ms.state==='ready'&&ms.tool==='search'&&document.activeElement?.id==='msgSearch'&&$('.msg-results',stream)){fillResults($('.msg-results',stream));return;}   // 받는 중에도 검색칸을 갈아 끼우지 않는다
 const find=$('#msgFind'),findValue=find?.value,findFocus=document.activeElement===find;
 const top=stream.scrollTop,talk=!!(ms.peer||ms.room);
 // 위로 올려 읽는 중이면 첫 보이는 말풍선을 기준으로 — 앞쪽 글이 빠지거나 사진 높이가 달라도 읽던 글이 그대로 (codex1 회신 2 #6)
 const box0=stream.getBoundingClientRect().top,anchor=talk&&same&&ms.follow===false?[...stream.querySelectorAll('.msg[data-id]')].find(e=>e.getBoundingClientRect().bottom>box0):null,
  anchorId=anchor?.dataset.id,anchorAt=anchor&&anchor.getBoundingClientRect().top-box0;
 const tf=document.activeElement?.id==='msgTodoTitle'?[document.activeElement.selectionStart,document.activeElement.selectionEnd]:null;
 if(!same){ms.follow=true;ms.lastId=null;jump.hidden=true;}
 const last=talk?ms.history[ms.history.length-1]:null;
 if(talk&&same&&!ms.follow&&last&&last.id!==ms.lastId&&!last.outgoing)jump.hidden=false;
 ms.lastId=last?.id||null;
 back.hidden=!(ms.peer||ms.room);more.hidden=!(f&&f.state==='accepted');
 title.textContent=r?r.name:f?'@'+f.handle:ms.peer||ms.room?'대화':'메신저';
 if(r)title.dataset.raw='';else delete title.dataset.raw;
 avatar.innerHTML=f?'':icon('people');if(f)avatar.textContent=(f.handle||'?')[0].toUpperCase();
 avatar.classList.toggle('verified',!!f?.verified);
 stream.textContent='';stream.dataset.view=view;
 if(ms.room)drawRoom(r);else if(ms.peer)drawTalk(f);else drawList();
 const again=$('#msgFind');if(again&&findValue!=null){again.value=findValue;if(findFocus)again.focus();}
 stream.scrollTop=talk?(ms.follow!==false?stream.scrollHeight:top):(same?top:0);
 const again2=anchorId&&[...stream.querySelectorAll('.msg[data-id]')].find(e=>e.dataset.id===anchorId);
 if(again2)stream.scrollTop+=again2.getBoundingClientRect().top-stream.getBoundingClientRect().top-anchorAt;
 const tt=tf&&$('#msgTodoTitle',stream);if(tt){tt.focus({preventScroll:true});tt.setSelectionRange(...tf);}
 syncCompose();
}
// 친구 줄 오른쪽의 그룹 고르기 (마스터 2026-11-19) — 목록에서 바로 넣고 뺀다. 바꾸면 바로 저장.
function groupPick(f){
 const sel=el('select','select msg-group-select');sel.dataset.peer=f.account_id;
 sel.setAttribute('aria-label','@'+(f.handle||'')+' 그룹');
 sel.append(new Option('그룹 없음',''));ms.groups.forEach(g=>{const o=new Option(g.name,g.id);o.dataset.raw='';sel.append(o);});
 sel.value=ms.groups.some(g=>g.id===f.group)?f.group:'';
 sel.onchange=async()=>{try{await call('messenger_group_assign',{account_id:f.account_id,gid:sel.value});const g=ms.groups.find(x=>x.id===sel.value);
  await loadFriends();status(g?VaderI18n.t('@{0} 님을 {1} 에 넣었어요',f.handle,g.name):VaderI18n.t('@{0} 님을 그룹에서 뺐어요',f.handle),false,true);$('.msg-group-select[data-peer="'+f.account_id+'"]',stream)?.focus();}catch(e){}};
 return sel;
}
// 목록 — [대화] [친구] 두 탭 + 오른쪽 돋보기(이 PC 목록 안 거르기)·사람+(정확한 @아이디로 찾기) (마스터 2026-12-02, codex1·anti1 합의)
// 대화 탭은 방·1:1·지난 대화를 한 목록에 최근순으로. 본문 미리보기는 없다. 검색어는 서버·AI 로 가지 않는다.
const talkUnread=f=>(f.state==='accepted'||f.state==='ended')&&unread(f);
const talkCount=()=>ms.friends.filter(talkUnread).length+ms.rooms.filter(r=>r.unread||r.state==='invited').length;
const askCount=()=>ms.friends.filter(f=>f.state==='pending'&&!f.mine).length;
const hit=(...words)=>!ms.q||words.some(w=>String(w||'').toLowerCase().includes(ms.q.trim().toLowerCase().replace(/^@/,'')));
function when(at){
 if(!at)return '';const d=new Date(at*1000),now=new Date(),day=x=>new Date(x.getFullYear(),x.getMonth(),x.getDate()).getTime(),gap=(day(now)-day(d))/864e5;
 return gap<1?d.toLocaleTimeString(VaderI18n.lang==='en'?'en-US':'ko-KR',{hour:'2-digit',minute:'2-digit'}):gap<2?VaderI18n.word('어제'):(d.getMonth()+1)+'/'+d.getDate();
}
function drawList(){
 stream.removeAttribute('role');form.hidden=true;
 status(ms.state==='ready'?(ms.handle?VaderI18n.t('{0} 으로 대화해요','@'+ms.handle):''):'');
 if(ms.state!=='ready'){stream.append(gateNote());return;}
 const tab=ms.tab||'talks',bar=el('div','msg-bar'),tabs=el('div','msg-tabs');tabs.setAttribute('role','tablist');
 for(const [k,label,n,unit] of [['talks','대화',talkCount(),'확인할 대화'],['friends','친구',askCount(),'받은 요청']]){
  const b=btn('','tab','msg-tab',{tab:k});b.setAttribute('role','tab');b.setAttribute('aria-selected',String(tab===k));
  b.append(el('span',null,VaderI18n.word(label)));if(n)b.append(el('span','msg-tab-n',String(n)));
  b.setAttribute('aria-label',VaderI18n.word(label)+(n?VaderI18n.t(', {0} {1}건',VaderI18n.word(unit),n):''));tabs.append(b);}
 const tools=el('div','msg-tools');
 for(const [k,ic,name] of [['search','search','목록 검색'],['find','userAdd','아이디로 친구 찾기']]){
  const b=btn('','tool','icon-button msg-tool',{tool:k});if(ic==='search')b.innerHTML=icon('search');else b.innerHTML=icon('userAdd');b.setAttribute('aria-label',VaderI18n.word(name));b.title=VaderI18n.word(k==='search'?'검색':'친구 찾기');
  b.setAttribute('aria-expanded',String(ms.tool===k));tools.append(b);}
 bar.append(tabs,tools);stream.append(bar);
 if(ms.tool==='search'){const s=el('div','msg-search');
  s.innerHTML='<label class="sr-only" for="msgSearch">목록 검색</label><input id="msgSearch" type="search" autocomplete="off" spellcheck="false" maxlength="40">';
  $('label',s).textContent=VaderI18n.word('목록 검색');const i=$('input',s);i.placeholder=VaderI18n.word(tab==='talks'?'대화 이름 검색':'친구 이름·아이디 검색');i.value=ms.q||'';
  i.oninput=()=>{ms.q=i.value;fillResults($('.msg-results',stream));};stream.append(s);}   // 결과만 — 입력칸·커서·한글 조합은 그대로 (codex1 ux 회신 1 #4)
 if(ms.tool==='find'){const find=el('form','msg-find');
  find.innerHTML='<label class="sr-only" for="msgFind">아이디로 친구 찾기</label><div class="chat-box"><input id="msgFind" autocomplete="off" spellcheck="false" maxlength="21" placeholder="@아이디 입력 후 Enter" aria-describedby="msgFindHelp"><button class="button ghost" type="submit">찾기</button></div><p id="msgFindHelp" class="chat-note">정확한 @아이디로만 찾아요</p>';
  find.onsubmit=e=>{e.preventDefault();findHandle($('#msgFind').value);};stream.append(find);
  if(ms.found){const r=el('div','msg-found');r.setAttribute('role','status');
   if(ms.found.found){const known=friend(ms.found.account_id);r.append(el('span','msg-handle','@'+ms.found.handle));
    r.append(known?.state==='accepted'?btn('대화 열기','open','button primary',{id:known.account_id}):known&&live(known)?el('span','muted small','요청을 보냈어요'):btn('친구 요청','request','button primary',{id:ms.found.account_id}));}
   else r.append(el('span','muted','찾지 못했어요. 아이디를 정확히 입력했는지 확인해 주세요.'));
   find.append(r);}}
 const results=el('div','msg-results');stream.append(results);fillResults(results);
}
function fillResults(out){if(!out)return;out.replaceChildren();(ms.tab==='friends'?drawFriends:drawTalks)(out);}
function drawTalks(out){
 const invites=ms.rooms.filter(r=>r.state==='invited'&&hit(r.invited_by_handle,r.name));
 if(invites.length){const ul=el('ul','msg-list msg-invites');
  invites.forEach(r=>{const li=el('li','msg-row'),who=el('span','msg-handle',VaderI18n.t('@{0} 님의 방 초대',r.invited_by_handle||''));who.dataset.raw='';
   li.append(who,el('small','muted',VaderI18n.t('{0}명',r.joined)),btn('수락','roomAccept','button primary',{room:r.id}),btn('거절','roomDecline','button ghost',{room:r.id}));ul.append(li);});
  out.append(ul);}
 const head=el('div','msg-rooms-head');head.append(el('h3','msg-group','대화'),btn(ms.making?'닫기':'+ 방 만들기','roomNew','text-button'));out.append(head);
 if(ms.making)out.append(roomForm());
 const items=[...ms.rooms.filter(r=>r.state!=='invited'&&(r.state!=='ended'||r.last)&&hit(r.name,...r.members.map(x=>x.handle))).map(r=>({at:r.last||0,li:roomRow(r)})),
  ...ms.friends.filter(f=>(f.state==='accepted'||f.state==='ended')&&f.active&&hit(f.handle)).map(f=>({at:f.active,li:row(f,true)}))].sort((a,b)=>b.at-a.at);
 if(!items.length){out.append(el('p','chat-note',ms.q?'찾는 대화가 없어요.':'아직 대화가 없어요. [친구] 탭에서 친구를 누르면 대화를 시작해요.'));return;}
 const ul=el('ul','msg-list');items.forEach(x=>ul.append(x.li));out.append(ul);
}
// 이름 왼쪽 빨간 숫자 — 안 읽은 글 수 (마스터 2026-12-03). 99 넘으면 99+
function named(name,n){const w=el('span','msg-name');if(n>0){const c=el('span','msg-count',n>99?'99+':String(n));c.dataset.raw='';c.setAttribute('aria-label',VaderI18n.t('새 메시지 {0}',n));w.append(c);}w.append(name);return w;}
function roomRow(r){
 const li=el('li','msg-row room-row'),b=btn('','roomOpen','msg-person',{room:r.id}),name=el('span','msg-handle',r.name);name.dataset.raw='';
 b.append(el('span','friend-orb room-orb',String(r.members.filter(x=>x.state==='joined').length)),named(name,r.unread));
 if(r.state==='ended')b.append(el('small','muted','기록만 보기'));b.append(el('time','msg-when',when(r.last)));li.append(b);return li;
}
function drawFriends(out){
 const named=new Set(ms.groups.map(g=>g.id)),inGroup=g=>f=>f.state==='accepted'&&f.group===g.id;
 const groups=[['받은 요청',f=>f.state==='pending'&&!f.mine],...ms.groups.map(g=>[g.name,inGroup(g),true]),['친구',f=>f.state==='accepted'&&!named.has(f.group)]];
 let any=false;
 for(const [label,pick,mine] of groups){const fs=ms.friends.filter(f=>pick(f)&&hit(f.handle,mine&&label));if(!fs.length)continue;any=true;
  const head=el('h3','msg-group',label);if(mine)head.dataset.raw='';out.append(head);const list=el('ul','msg-list');   // 그룹 이름은 사용자가 지은 것 — 번역하지 않는다
  fs.forEach(f=>list.append(row(f)));out.append(list);}
 if(!any)out.append(el('p','chat-note',ms.q?'찾는 친구가 없어요.':'아직 친구가 없어요. 오른쪽 위 사람+ 를 눌러 아이디로 찾아 요청을 보내 보세요.'));
 // 보낸 요청·차단은 접어 둔다
 const rest=ms.friends.filter(f=>(f.state==='pending'&&f.mine||f.state==='blocked')&&hit(f.handle));
 if(rest.length){const d=el('details','msg-groups'),s=el('summary',null,'보낸 요청·차단');s.append(el('span','muted',String(rest.length)));d.append(s);
  const ul=el('ul','msg-list');rest.forEach(f=>ul.append(row(f)));d.append(ul);out.append(d);}
 out.append(groupManager());
}
// 그룹 관리 — 접어 두는 칸. 만들기·이름 바꾸기·지우기(두 번 눌러). 친구를 넣는 곳은 대화 머리의 그룹 고르기.
function groupManager(){
 const d=el('details','msg-groups');d.open=ms.groupsOpen;d.ontoggle=()=>{ms.groupsOpen=d.open;};
 const s=el('summary',null,'그룹 관리');if(ms.groups.length)s.append(el('span','muted',String(ms.groups.length)));d.append(s);
 const add=el('form','msg-group-add');
 add.innerHTML='<label class="sr-only" for="msgGroupNew">새 그룹 이름</label><div class="chat-box"><input id="msgGroupNew" maxlength="20" autocomplete="off" placeholder="새 그룹 이름 (예: 구매팀)"><button class="button ghost" type="submit">만들기</button></div>';
 add.onsubmit=async e=>{e.preventDefault();const v=$('#msgGroupNew').value;if(!v.trim())return;
  try{ms.groups=await call('messenger_group_save',{name:v});ms.groupsOpen=true;draw();status('그룹을 만들었어요. 친구 목록에서 각 친구 오른쪽의 그룹을 고르면 들어가요.');$('#msgGroupNew')?.focus();}catch(e){}};
 d.append(add);
 if(ms.groups.length){const ul=el('ul','msg-list msg-group-list');
  ms.groups.forEach(g=>{const li=el('li','msg-row');
   if(ms.renaming===g.id){const f=el('form','msg-group-rename');
    f.innerHTML='<label class="sr-only" for="msgGroupName">그룹 이름</label><div class="chat-box"><input id="msgGroupName" maxlength="20" autocomplete="off"><button class="button ghost" type="submit">저장</button></div>';
    f.onsubmit=async e=>{e.preventDefault();try{ms.groups=await call('messenger_group_save',{name:$('#msgGroupName').value,gid:g.id});ms.renaming=null;await loadFriends();}catch(e){}};
    li.append(f,btn('취소','groupRenameCancel','text-button'));ul.append(li);
    queueMicrotask(()=>{const i=$('#msgGroupName');if(i&&!i.value){i.value=g.name;i.focus();i.select();}});return;}
   // 그룹을 누르면 소속 친구가 펼쳐진다 (마스터 2026-11-19). 친구마다 [빼기], 아래에 이름 바꾸기·지우기.
   const members=ms.friends.filter(f=>f.group===g.id&&f.state!=='blocked'),dd=el('details','msg-group-item');
   dd.open=ms.groupShown===g.id;dd.ontoggle=()=>{if(dd.open)ms.groupShown=g.id;else if(ms.groupShown===g.id)ms.groupShown=null;};
   const sum=el('summary');const gn=el('span','msg-handle',g.name);gn.dataset.raw='';sum.append(gn,el('small','muted','친구 '+members.length));dd.append(sum);
   const box=el('div','msg-group-body');
   if(members.length){const ml=el('ul','msg-members');
    members.forEach(f=>{const m=el('li');m.append(el('span','friend-orb',(f.handle||'?')[0].toUpperCase()),el('span','msg-handle','@'+(f.handle||'알 수 없음')),btn('빼기','groupKick','text-button',{id:f.account_id,gid:g.id}));ml.append(m);});
    box.append(ml);}
   else box.append(el('p','muted small msg-group-empty','아직 친구가 없어요. 위 친구 목록에서 친구 오른쪽의 그룹을 고르면 들어와요.'));
   const acts=el('div','msg-group-acts');acts.append(btn('이름 바꾸기','groupRename','text-button',{gid:g.id}),btn('지우기','groupDelete','text-button',{gid:g.id}));
   box.append(acts);dd.append(box);li.append(dd);
   ul.append(li);});
  d.append(ul);}
 return d;
}
// ── 그룹 채팅방 (2026-11-26) — 방 초대만으로 대화. 확인 안 된 멤버는 경고만, 방 이름은 이 PC 에만 ──
function roomForm(){
 const f=el('form','msg-room-new'),fs=ms.friends.filter(x=>x.state==='accepted');
 f.append(el('p','chat-note','초대할 친구를 고르세요. 방에 들어온 멤버끼리는 친구가 아니어도 이야기할 수 있어요.'));
 if(!fs.length){f.append(el('p','muted small','먼저 친구를 추가해 주세요.'));return f;}
 const ul=el('ul','msg-room-pick');
 fs.forEach(x=>{const li=el('li'),l=el('label'),c=document.createElement('input');c.type='checkbox';c.value=x.account_id;c.checked=ms.pick.has(x.account_id);
  c.onchange=()=>{c.checked?ms.pick.add(x.account_id):ms.pick.delete(x.account_id);const go=$('[data-m="roomCreate"]',f);if(go)go.disabled=!ms.pick.size;};
  l.append(c,el('span','msg-handle','@'+(x.handle||'')));li.append(l);ul.append(li);});
 f.append(ul);
 const n=el('div','chat-box');n.innerHTML='<label class="sr-only" for="roomName">방 이름</label><input id="roomName" maxlength="30" autocomplete="off" placeholder="방 이름 (이 PC 에만 보여요 · 비우면 멤버 이름)">';
 const go=btn('방 만들기','roomCreate','button primary');go.disabled=!ms.pick.size;n.append(go);f.append(n);
 f.onsubmit=e=>{e.preventDefault();go.click();};
 return f;
}
// 비서에게 내 글 보여주기 (2026-11-27, codex1 next3 ①) — 대화마다, 기본 꺼짐. 켠 뒤 내가 보낸 글만 할 일 [비서에게 묻기] 때 AI 로.
// 받은 글은 절대 안 간다. 보내는 곳(연결된 AI)을 켜기 전에 보인다.
function assistToggle(conv){
 // 가장 최근 조회만 반영한다 — 대화를 옮기거나 AI 를 바꾼 뒤 늦게 온 옛 답이 이름·상태를 덮지 않게 (codex1 회신 3 #2)
 if(ms.assist==null){const seq=ms.assistSeq=(ms.assistSeq||0)+1;ms.assist=[];ms.assistReady=false;
  ms.assistFailed=false;
  // 1:1 이면 '받은 글도' 의 양쪽 허용을 서버에 같이 묻는다 (2026-11-27 — 서버에서 확인)
  const peer=conv.startsWith('dm:')?conv.slice(3):null;ms.assistRecv=null;
  Promise.all([api('messenger_assist'),api('todo_ai_target'),peer?api('messenger_assist_recv',{account_id:peer}):null]).then(([on,t,rv])=>{if(seq!==ms.assistSeq)return;ms.assist=Array.isArray(on)?on:[];ms.assistAi=t?.label||'';ms.assistRecv=rv||null;ms.assistReady=true;draw();})
   .catch(()=>{if(seq!==ms.assistSeq)return;ms.assistFailed=true;draw();});}   // 실패는 '확인 못 함' + [다시 확인] (codex1 회신 4 #2)
 const on=ms.assist.includes(conv),box=el('div','msg-assist');
 const b=btn('비서에게 내 글 보여주기','assist','msg-assist-switch',{conv});
 if(!ms.assistReady){b.disabled=true;b.setAttribute('aria-busy','true');}   // 실제 상태를 읽기 전에는 '꺼짐' 으로 누르게 하지 않는다
 b.setAttribute('role','switch');b.setAttribute('aria-checked',String(on));const k=el('span','toggle');k.setAttribute('aria-hidden','true');k.append(el('span'));b.append(k);
 if(ms.assistFailed)box.append(el('p','chat-note warn','비서 허용 상태를 확인하지 못했어요.'),btn('다시 확인','assistRetry','text-button'));
 box.append(b,el('p','chat-note',VaderI18n.t('켜면 이 대화에서 앞으로 내가 보내는 글만(받은 글은 빼고) 할 일 [비서에게 묻기] 를 누를 때 {0} 로 가요. 보낸 뒤에는 되돌릴 수 없어요.',ms.assistAi||VaderI18n.word('연결된 AI'))));
 // 두 번째 단계 — 받은 글도(서로 허용). 서버에 묻지 못했으면 꺼짐으로 확정하지 않고 '확인 못 함' + [다시 확인]·[받은 글 끄기]
 // 끄는 중(서버에 아직 안 닿음)이면 '내 글' 을 꺼도 그 안내를 보인다 (codex1 next4 회신 3 #2)
 const rv=ms.assistRecv;
 if(conv.startsWith('dm:')&&rv){
  if(rv.pending)box.append(el('p','chat-note warn',VaderI18n.word('끄는 중이에요 · 서버에 닿으면 상대 쪽에서도 꺼져요')));
  if(on&&rv.unknown){
   box.append(el('p','chat-note warn',VaderI18n.word('받은 글 허용 상태를 확인하지 못했어요.')),btn('다시 확인','assistRetry','text-button'),btn('받은 글 끄기','assistRecvOff','text-button',{conv}));
  }else if(on){
   const r=btn('받은 글도 함께 (서로 허용)','assistRecv','msg-assist-switch',{conv});r.setAttribute('role','switch');r.setAttribute('aria-checked',String(!!rv.mine));
   const k2=el('span','toggle');k2.setAttribute('aria-hidden','true');k2.append(el('span'));r.append(k2);
   box.append(r,el('p','chat-note',VaderI18n.t('서로 허용이에요. 켜면 상대도 내가 보낸 글을 상대가 고른 AI 에 넣을 수 있어요. 두 사람이 모두 켠 뒤의 글만 각자의 할 일 제안·답장 초안에 쓰이고, 내 쪽에서는 {0} 로 가요.',ms.assistAi||VaderI18n.word('연결된 AI'))));
   if(!rv.pending)box.append(el('p','chat-note'+(rv.mine&&rv.theirs?'':' muted'),rv.mine&&rv.theirs?VaderI18n.word('두 사람 모두 켰어요'):rv.theirs?VaderI18n.word('상대는 켰어요 · 나도 켜면 받은 글도 가요'):VaderI18n.word('상대가 아직 안 켰어요 · 그 전에는 받은 글이 안 가요')));
   if(rv.mine&&rv.theirs&&!rv.pending)box.append(btn('답장 초안','replyDraft','button ghost msg-draft',{conv}));
  }
 }
 return box;
}
function drawRoom(r){
 stream.setAttribute('role','log');form.hidden=false;
 if(!r){stream.append(el('p','chat-note','이 방은 더 이상 열 수 없어요.'));status('');return;}
 const joined=r.members.filter(x=>x.state==='joined'),unchecked=joined.filter(x=>!x.me&&!x.verified),old=joined.filter(x=>!x.me&&!x.ready);
 status(r.state!=='joined'?VaderI18n.word('나온 방이에요 · 기록만 볼 수 있어요'):VaderI18n.t('{0}명',joined.length)+(unchecked.length?' · '+VaderI18n.t('안전 번호 확인 안 된 멤버 {0}',unchecked.length):''),!!unchecked.length,true);
 if(r.state==='joined')stream.append(roomPanel(r));
 if(r.state==='joined'&&unchecked.length){const w=el('p','msg-room-warn','안전 번호를 확인하지 않은 멤버가 있어요. 방 초대만으로 대화하므로 민감한 내용은 확인한 뒤에 보내세요.');stream.append(w);}
 if(r.state==='joined'&&old.length)stream.append(el('p','chat-note',VaderI18n.t('{0}명은 앱을 업데이트해야 이 방 글을 받아요',old.length)));
 if(!ms.history.length)stream.append(el('p','chat-note msg-empty','아직 주고받은 메시지가 없어요.'));
 ms.history.forEach(m=>stream.append(bubble(m,true)));
}
// 접힌 줄 하나 — 제목·비서 상태를 한눈에, 누르면 펼친다 (2026-12-03 마스터 요청: 드릴다운/업). 방·1:1 같은 모양, 펼침은 함께 기억
function settingsPanel(label,conv,items){
 const d=el('details','msg-room-panel');d.open=ms.membersOpen;d.ontoggle=()=>{ms.membersOpen=d.open;};
 const assist=assistToggle(conv),s=el('summary',null,label);
 if(ms.assistReady)s.append(el('small','muted',VaderI18n.word(ms.assist.includes(conv)?'비서 켜짐':'비서 꺼짐')));
 d.append(s,...items.slice(0,1),assist,...items.slice(1));
 return d;
}
function roomPanel(r){
 const joined=r.members.filter(x=>x.state==='joined'),items=[];
 const ul=el('ul','msg-members');
 r.members.forEach(x=>{const li=el('li');li.append(el('span','friend-orb',(x.handle||'?')[0].toUpperCase()),el('span','msg-handle','@'+(x.handle||'알 수 없음')));
  const tags=[x.me?'나':'',x.account_id===r.owner?'방장':'',x.state==='invited'?'초대 중':!x.me&&!x.verified?'확인 안 됨':''].filter(Boolean);
  if(tags.length)li.append(el('small',tags.includes('확인 안 됨')?'warn':'muted',tags.map(t=>VaderI18n.word(t)).join(' · ')));
  if(r.mine&&!x.me)li.append(btn('내보내기','roomKick','text-button',{room:r.id,id:x.account_id}));
  ul.append(li);});
 items.push(ul);
 const rn=el('form','msg-room-rename');
 rn.innerHTML='<label class="sr-only" for="roomRename">방 이름</label><div class="chat-box"><input id="roomRename" maxlength="30" autocomplete="off" placeholder="방 이름"><button class="button ghost" type="submit">이름 저장</button></div><p class="chat-note">이름은 이 PC 에만 보여요. 메신저를 다른 PC 로 옮기면 멤버 이름으로 돌아가요.</p>';
 queueMicrotask(()=>{const i=$('#roomRename');if(i&&!i.value&&r.named)i.value=r.name;});
 rn.onsubmit=async e=>{e.preventDefault();try{ms.rooms=await call('messenger_room_rename',{room:r.id,name:$('#roomRename').value});publish();draw();status('방 이름을 바꿨어요');}catch(e){}};
 items.push(rn);
 if(r.mine){const out=ms.friends.filter(f=>f.state==='accepted'&&!r.members.some(x=>x.account_id===f.account_id));
  if(out.length){const inv=el('div','chat-box msg-room-invite'),sel=el('select','select');sel.id='roomInvitePick';sel.setAttribute('aria-label','초대할 친구');
   out.forEach(f=>sel.append(new Option('@'+(f.handle||''),f.account_id)));inv.append(sel,btn('초대','roomInvite','button ghost',{room:r.id}));items.push(inv);}}
 items.push(btn('방 나가기','roomLeave','text-button danger',{room:r.id}));
 return settingsPanel(VaderI18n.t('멤버 {0} · 방 설정',joined.length),'room:'+r.id,items);
}
function row(f,talk=false){
 const li=el('li','msg-row'),handle='@'+(f.handle||'알 수 없음');
 if(f.state==='accepted'||f.state==='ended'){
  const b=btn('','open','msg-person',{id:f.account_id}),n=unread(f)?Math.max(1,f.unread||0):0;
  b.append(el('span','friend-orb',(f.handle||'?')[0].toUpperCase()),named(el('span','msg-handle',handle),n));
  const t=f.state==='ended'?'기록만 보기':f.changed?'키 바뀜':!f.ready?'상대가 메신저를 열면 대화할 수 있어요':!f.verified?'안전 번호 확인 필요':'';
  if(t)b.append(el('small',f.changed?'warn':'muted',t));if(talk)b.append(el('time','msg-when',when(f.active)));li.append(b);
  if(!talk&&f.state==='accepted'&&ms.groups.length)li.append(groupPick(f));return li;}
 li.append(el('span','msg-handle',handle));
 if(f.state==='blocked')li.append(btn('차단 해제','unblock','text-button',{id:f.account_id}));
 else if(!f.mine)li.append(btn('수락','accept','button primary',{id:f.account_id}),btn('거절','remove','button ghost',{id:f.account_id}));
 else li.append(el('small','muted','답을 기다리는 중'),btn('취소','remove','text-button',{id:f.account_id}));
 return li;
}
// 메신저 시작 팝업 (2026-12-03) — 웹 계정 화면과 같은 안내·같은 서버 규칙(join). 웹으로 가지 않는다
function openJoin(){
 const d=modal('<form id="msgJoin">'+heading('메신저 시작')
  +'<p class="dialog-copy">아이디를 아는 사람과 친구를 맺고 대화합니다. 대화는 PC 사이에서 암호화되어, 운영자도 내용을 읽을 수 없습니다.</p>'
  +'<p class="dialog-copy">서버가 아는 것: 누가 누구와 친구인지, 누가 언제 얼마만큼 보냈는지. 서버는 받는 PC 가 가져갈 때까지 암호문만 맡아 둡니다. 30일 안에 가져가지 않으면 더는 받을 수 없고, 매일 한 번 하는 정리 때 지웁니다. 환자 정보 같은 업무 자료는 보내지 마세요. 메신저는 계정당 PC 한 대에서 씁니다.</p>'
  +'<div class="settings-field"><label for="joinHandle">내 아이디</label><input id="joinHandle" required autocomplete="off" spellcheck="false" maxlength="20" pattern="[a-z][a-z0-9_]{2,19}" placeholder="예: kim_buy" autofocus>'
  +'<p class="chat-note">영어 소문자로 시작하는 3~20자. 소문자·숫자·밑줄(_)만 씁니다. 친구는 이 아이디를 정확히 알아야 나를 찾을 수 있어요. 한 번 쓴 아이디는 바꾼 뒤에도 다른 사람이 쓸 수 없어요.</p></div>'
  +'<label class="check"><input type="checkbox" id="joinAdult" required> 만 14세 이상이며, 위 안내를 읽었습니다.</label>'
  +'<p id="dialogError" role="alert"></p><div class="actions"><button type="submit" class="button primary">메신저 시작</button></div></form>');
 const h=$('#joinHandle',d);h.oninput=()=>{const v=h.value.toLowerCase();if(v!==h.value)h.value=v;};
 $('#msgJoin',d).onsubmit=async e=>{e.preventDefault();const go=$('#msgJoin button[type=submit]',d);go.disabled=true;
  try{await api('messenger_join',{handle:h.value,adult:$('#joinAdult',d).checked});d.close();ms.state=null;ms.error=null;draw();tick();}
  catch(err){$('#dialogError',d).textContent=err.message;go.disabled=false;h.focus();}};
}
function gateNote(){
 const p=el('div','chat-gate msg-gate');
 p.append(el('span',null,{not_joined:'메신저를 쓰려면 만 14세 이상 확인과 @아이디가 필요해요.',
  other_pc:'다른 PC 에서 이 계정의 메신저를 쓰고 있었어요. 이 PC 로 옮기면 그 PC 의 지난 대화는 이 PC 로 오지 않고, 아직 받지 못한 메시지는 사라져요. 친구들은 안전 번호를 다시 확인해야 해요.',
  off:(ms.error?ms.error+' ':'')+'로그인과 인터넷 연결을 확인해 주세요.'}[ms.state]||'메신저에 연결하는 중…'));
 if(ms.state==='not_joined')p.append(btn('메신저 시작','join','button primary'));   // 웹으로 가지 않고 이 창에서 (2026-12-03)
 if(ms.state==='other_pc')p.append(btn('이 PC 로 메신저 옮기기','move','button primary'));   // 안내를 읽고 두 번 눌러 확인 (2026-11-25)
 if(ms.state&&ms.state!=='ready')p.append(btn('다시 확인','retry'));
 return p;
}
function drawTalk(f){
 stream.setAttribute('role','log');form.hidden=false;
 if(!f){stream.append(el('p','chat-note','이 대화는 더 이상 열 수 없어요.'));status('');return;}
 status(f.state!=='accepted'?'친구가 아니에요 · 기록만 볼 수 있어요':!f.ready?'상대가 아직 메신저를 열지 않았어요':f.verified?'안전 번호 확인됨':f.changed?'상대의 키가 바뀌었어요':'안전 번호를 확인해 주세요',f.changed);
 const showSafety=f.state==='accepted'&&f.ready&&(!f.verified||ms.safety?.open);
 if(showSafety)stream.append(safetyPanel(f));
 if(f.state==='accepted'&&f.verified)stream.append(settingsPanel(VaderI18n.word('대화 설정'),'dm:'+f.account_id,showSafety?[]:[btn('안전 번호 다시 보기','safety','text-button msg-safety-link')]));
 if(!ms.history.length&&f.verified)stream.append(el('p','chat-note msg-empty','아직 주고받은 메시지가 없어요.'));
 ms.history.forEach(m=>stream.append(bubble(m)));
}
function safetyPanel(f){
 const s=el('section','msg-safety'+(f.changed?' changed':''));s.setAttribute('aria-labelledby','safetyTitle');
 const h=el('h3',null);h.id='safetyTitle';h.innerHTML=icon('shield');
 h.append(f.verified?'안전 번호':f.changed?'안전 번호를 다시 확인해 주세요':'처음 대화하기 전에 안전 번호를 확인해요');s.append(h);
 if(f.changed){const w=el('p','warn','@'+f.handle+' 님의 키가 바뀌었어요. PC 를 바꿨을 수 있어요. 다시 확인하기 전에는 보내지 않아요.');w.setAttribute('role','alert');s.append(w);}
 s.append(el('p',null,'@'+f.handle+' 님 화면에도 같은 숫자가 보이는지 전화나 직접 만나서 확인하세요. 서버를 거치지 않는 방법이어야 해요.'));
 const number=ms.safety?.peer===f.account_id?ms.safety.number:null;
 const grid=el('div','safety-grid');grid.setAttribute('aria-label','안전 번호');
 if(number)number.split(' ').forEach(g=>grid.append(el('span',null,g)));else grid.append(el('span','muted safety-wait','번호를 만드는 중…'));
 s.append(grid);
 if(!f.verified){const b=btn('번호가 같아요','verify','button primary',{id:f.account_id,number:number||''});b.disabled=!number;s.append(b);}
 else s.append(btn('닫기','safetyClose','text-button'));
 return s;
}
const STATES={queued:'보내는 중',failed:'보내지 못했어요',unreadable:'읽을 수 없는 메시지'};
// 사진 (2026-11-25) — 받은 사진의 상태. ok 만 그린다. 그림은 코어가 다시 만든 JPEG(data URL)만 받는다.
const PHOTO={waiting:'사진 받는 중…',expired:'기한이 지나 받지 못한 사진',broken:'손상돼 열 수 없는 사진',unchecked:'안전 번호 확인 전에 받은 사진은 열지 않아요'};
const photoCache=new Map();
function photo(m){
 const f=el('figure','msg-photo-frame');
 if(m.image.state!=='ok'){f.append(el('span','msg-photo-note',PHOTO[m.image.state]||PHOTO.broken));return f;}
 const img=document.createElement('img');img.alt=m.outgoing?'보낸 사진':'받은 사진';
 if(m.image.w&&m.image.h)img.style.aspectRatio=m.image.w+' / '+m.image.h;
 const show=src=>{img.src=src;img.onclick=()=>viewPhoto(src,img.alt,m.id);};
 if(photoCache.has(m.id))show(photoCache.get(m.id));
 else api('messenger_image',{message_id:m.id}).then(r=>{photoCache.set(m.id,r.src);if(photoCache.size>40)photoCache.delete(photoCache.keys().next().value);show(r.src);}).catch(()=>{f.replaceChildren(el('span','msg-photo-note',PHOTO.waiting));});
 img.tabIndex=0;img.onkeydown=e=>{if(e.key==='Enter'&&img.src)viewPhoto(img.src,img.alt,m.id);};
 f.append(img);return f;
}
// 저장 — 이 PC 의 '다른 이름으로 저장' 창 (2026-12-03). 고른 곳에만 쓴다
async function saveAs(id){try{const r=await api('messenger_save',{message_id:id});if(r.saved)status(VaderI18n.t('{0} 로 저장했어요',r.name),false,true);}catch(e){status(e.message,true);}}
function viewPhoto(src,alt,id){
 const v=el('div','msg-viewer');v.setAttribute('role','dialog');v.setAttribute('aria-label',alt);
 const img=document.createElement('img');img.src=src;img.alt=alt;
 const fig=el('div','msg-viewer-body'),dl=btn('','','button primary msg-viewer-save');dl.innerHTML=icon('down');dl.append(el('span',null,'다운로드'));
 dl.onclick=e=>{e.stopPropagation();saveAs(id);};fig.append(img,dl);v.append(fig,el('span','msg-viewer-hint','누르거나 Esc 로 닫기'));
 const close=()=>{v.remove();document.removeEventListener('keydown',esc);};const esc=e=>{if(e.key==='Escape')close();};
 v.onclick=close;document.addEventListener('keydown',esc);document.body.append(v);
}
// 보내기 전: 코어가 다시 만든 미리보기만 보인다(원본은 화면에 안 남김). 확인한 사진만 보낸다.
const shots=$('#msgShots'),photoBtn=$('#msgPhoto'),fileIn=$('#msgFile');
ms.shots=[];
const PHOTO_MAX=20*1024*1024,SHOTS_MAX=10,FILE_MAX=1572848;   // FILE_MAX = 코어 messenger_image.FILE_MAX (서버 칸 1.5MiB − 태그)
function canPhoto(){if(ms.room)return roomOf(ms.room)?.state==='joined'&&!ms.busy;const f=ms.peer&&friend(ms.peer);return !!f&&f.state==='accepted'&&f.verified&&!ms.busy;}
async function addPhotos(files){
 const f=ms.peer&&friend(ms.peer);
 if(!canPhoto())return status(ms.room?'들어가 있는 방에만 보낼 수 있어요':!f||f.state!=='accepted'?'친구에게만 보낼 수 있어요':'안전 번호를 확인한 뒤에 보낼 수 있어요',true);
 if(!ms.room&&!f.images)return status('상대가 아직 사진을 받을 수 없는 버전이에요. 상대가 앱을 업데이트하면 보낼 수 있어요.',true);
 const peer=draftKey(),read=file=>new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(String(r.result).split(',',2)[1]||'');r.onerror=()=>bad(new Error('파일을 읽지 못했어요.'));r.readAsDataURL(file);});
 for(const file of [...files]){
  if(ms.shots.length>=SHOTS_MAX){status(VaderI18n.t('한 번에 {0}개까지 보낼 수 있어요',SHOTS_MAX),true);break;}
  const path=typeof file==='string'?file:'';   // 창이 끌기를 가로채면 경로만 온다 — 형식·크기는 코어가 본다
  // JPG·PNG 는 사진(다시 만든 미리보기), 그 밖은 파일(이름·크기만, 받는 쪽은 저장만) — 2026-12-03
  const pic=path?/\.(jpe?g|png)$/i.test(path):['image/jpeg','image/png'].includes(file.type);
  if(!pic&&!ms.room&&!f.files){status('상대가 아직 파일을 받을 수 없는 버전이에요. 상대가 앱을 업데이트하면 보낼 수 있어요.',true);continue;}
  if(!path&&file.size>(pic?PHOTO_MAX:FILE_MAX)){status(pic?'사진은 20MB 까지 보낼 수 있어요.':'파일은 1.5MB 까지 보낼 수 있어요.',true);continue;}
  try{
   const p=pic?await api('messenger_prepare_image',path?{path}:{data:await read(file)})
    :await api('messenger_prepare_file',path?{path}:{data:await read(file),name:file.name});
   if(draftKey()!==peer){api('messenger_drop_image',{token:p.token}).catch(()=>{});return;}
   ms.shots.push(p);drawShots();
  }catch(e){status(e.message,true);}
 }
}
function dropShots(){for(const s of ms.shots)api('messenger_drop_image',{token:s.token}).catch(()=>{});ms.shots=[];drawShots();}
function drawShots(){
 shots.hidden=!ms.shots.length;shots.replaceChildren();if(!ms.shots.length)return;
 const row=el('div','msg-shot-row');
 ms.shots.forEach((s,i)=>{const t=el('div','msg-shot'+(s.file?' msg-shot-file':''));
  if(s.file){t.innerHTML=icon('file');const n=el('span','msg-shot-name',s.name);n.dataset.raw='';t.append(n,el('small','muted',size(s.size)));}
  else{const img=document.createElement('img');img.src=s.preview;img.alt=VaderI18n.t('보낼 사진 {0}',i+1);t.append(img);}
  const x=btn('×','shotRemove','msg-shot-x',{i:String(i)});x.setAttribute('aria-label',VaderI18n.t('{0}번째 빼기',i+1));t.append(x);row.append(t);});
 const f=friend(ms.peer),r=ms.room&&roomOf(ms.room),docs=ms.shots.some(s=>s.file);
 const label=docs?(r?VaderI18n.t('{0} 에 {1}개 보내기',r.name,ms.shots.length):VaderI18n.t('@{0} 님에게 {1}개 보내기',f?.handle||'',ms.shots.length))
  :r?VaderI18n.t('{0} 에 사진 {1}장 보내기',r.name,ms.shots.length):VaderI18n.t('@{0} 님에게 사진 {1}장 보내기',f?.handle||'',ms.shots.length);
 shots.append(row,el('p','msg-shot-warn',docs?'사진·파일 속 환자 이름·등록번호는 가려지지 않아요. 기관에서 허용한 자료만 보내세요.':'사진 속 환자 이름·등록번호·얼굴은 가려지지 않아요. 기관에서 허용한 자료만 보내세요.'),
  (()=>{const a=el('div','msg-shot-acts'),go=btn(label,'shotSend','button primary');if(r)go.dataset.raw='';a.append(go,btn('취소','shotCancel','button ghost'));return a;})());
}
async function sendShots(){
 const peer=ms.peer,room=ms.room,ep=ms.epoch;if(!(peer||room)||ms.busy||!ms.shots.length)return;
 ms.busy=true;syncCompose();
 // 응답을 기다리는 사이 다른 대화로 갔으면 그 결과를 지금 대화에 넣지 않는다 (codex1 사진 회신 2 P1-3)
 try{while(ms.shots.length&&ep===ms.epoch){const s=ms.shots[0];
   const kind=s.file?'file':'image',m=await api(room?'messenger_room_send_'+kind:'messenger_send_'+kind,room?{room,token:s.token}:{account_id:peer,token:s.token});
   ms.shots=ms.shots.filter(x=>x.token!==s.token);if(ep!==ms.epoch)break;ms.follow=true;merge(m);drawShots();draw();}}
 catch(e){if(ep===ms.epoch)status(e.message,true);}
 finally{ms.busy=false;syncCompose();drawShots();}
}
photoBtn.innerHTML=icon('image');
photoBtn.onclick=()=>{if(canPhoto())fileIn.click();else addPhotos([]);};
fileIn.onchange=()=>{const files=[...fileIn.files];fileIn.value='';addPhotos(files);};
// 끌어다 놓기는 대화창 안에서만 — 룬 실행용 드롭(메인)과 섞이지 않게 여기서 멈춘다
// 앱 창(Tauri)이 쏘는 끌기는 빈 dataTransfer 다 — 파일은 경로로 receiveDrop 에 온다
const hasFiles=e=>{const t=[...(e.dataTransfer?.types||[])];return !t.length||t.includes('Files');};
box.addEventListener('dragover',e=>{if(!(ms.peer||ms.room)||!hasFiles(e))return;e.preventDefault();e.stopPropagation();box.classList.add('dropping');});
box.addEventListener('dragleave',e=>{if(!box.contains(e.relatedTarget))box.classList.remove('dropping');});
box.addEventListener('drop',e=>{box.classList.remove('dropping');if(!(ms.peer||ms.room)||!hasFiles(e))return;e.preventDefault();e.stopPropagation();if(e.dataTransfer.files.length)addPhotos(e.dataTransfer.files);else ms.dropAt=Date.now();});
input.addEventListener('paste',e=>{const files=[...(e.clipboardData?.files||[])].filter(f=>f.type.startsWith('image/'));if(files.length){e.preventDefault();addPhotos(files);}});
// 할 일 공유 글(코어 todo.SHARE_MARK)은 말풍선에 '할 일' 로 — 글자 그대로 보이지 않게.
const SHARE='\u2063vader-todo:';
function shareText(m){
 if(!m.text.startsWith(SHARE))return m.text;
 try{const s=JSON.parse(m.text.slice(SHARE.length));
  return s.op==='share'?VaderI18n.t(m.outgoing?'할 일을 공유했어요 ·':'할 일을 공유받았어요 ·')+' '+s.title:VaderI18n.t(s.undo?'공유한 할 일을 다시 열었어요':'공유한 할 일을 끝냈어요');}
 catch{return '할 일 공유';}
}
function roomMeta(m){
 if(!m.outgoing)return m.state==='received'&&!m.trusted?'확인 안 된 멤버':'';
 return [m.unread?VaderI18n.t('안 읽음 {0}',m.unread):'',m.missed?VaderI18n.t('{0}명 못 받음',m.missed):''].filter(Boolean).join(' · ');
}
// 파일 말풍선 (2026-12-03) — 이름·크기. 누르면 바로 '다른 이름으로 저장'. 열지 않는다
const size=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.max(1,Math.round(n/1024))+' KB';
const FILE={waiting:'파일 받는 중…',expired:'기한이 지나 받지 못한 파일',broken:'손상돼 저장할 수 없는 파일',unchecked:'안전 번호 확인 전에 받은 파일은 저장하지 않아요'};
function fileCard(m){
 const ok=m.file.state==='ok',b=el(ok?'button':'div','msg-file');if(ok){b.type='button';b.onclick=()=>saveAs(m.id);b.title=VaderI18n.word('눌러서 다른 이름으로 저장');}
 b.innerHTML=icon('file');const t=el('span','msg-file-text'),n=el('span','msg-file-name',m.file.name);n.dataset.raw='';
 t.append(n,el('small','muted',ok?size(m.file.size)+' · '+VaderI18n.word('저장'):VaderI18n.word(FILE[m.file.state]||FILE.broken)));b.append(t);if(ok)b.insertAdjacentHTML('beforeend',icon('down'));return b;
}
function bubble(m,room=false){
 const d=el('div','msg '+(m.outgoing?'me':'ai')+(m.state==='failed'?' failed':'')+(m.state==='unreadable'?' unreadable':''));d.dataset.id=m.id;
 if(room&&!m.outgoing){const who=el('span','msg-from','@'+(m.handle||'알 수 없음'));d.append(who);}
 if(m.image||m.file){d.classList.add(m.file?'msg-doc':'msg-image');const body=el('div','msg-body');body.append(el('span','sr-only',m.outgoing?'나: ':'상대: '),m.file?fileCard(m):photo(m));d.append(body);
  const note=STATES[m.state]||(room?roomMeta(m):!m.outgoing&&!m.trusted?'안전 번호 확인 전에 받음':'');
  d.append(el('small','msg-meta',(note?VaderI18n.word(note)+' · ':'')+new Date(m.at*1000).toLocaleTimeString(VaderI18n.lang==='en'?'en-US':'ko-KR',{hour:'2-digit',minute:'2-digit'})));return d;}
 const body=el('div','msg-body');body.append(el('span','sr-only',m.outgoing?'나: ':'상대: '));
 const said=el('span');said.dataset.raw='';said.append(m.text==null?STATES.unreadable:shareText(m));body.append(m.text==null?STATES.unreadable:said);d.append(body);if(m.text?.startsWith(SHARE))d.classList.add('msg-todo');
 const note=STATES[m.state]&&m.text!=null?STATES[m.state]:room?roomMeta(m):!m.outgoing&&m.state==='received'&&!m.trusted?'안전 번호 확인 전에 받음':'';
 d.append(el('small','msg-meta',(note?VaderI18n.word(note)+' · ':'')+new Date(m.at*1000).toLocaleTimeString(VaderI18n.lang==='en'?'en-US':'ko-KR',{hour:'2-digit',minute:'2-digit'})));
 if(room&&m.outgoing&&m.state==='failed'&&m.text!=null)d.append(btn('다시 보내기','roomResend','text-button msg-resend',{id:m.id}));
 // [할 일로] (마스터 2026-12-04, codex1 messenger-phone-next §1) — 대화 안에서 첫 줄을 제목 초안으로 보이고, 고쳐서 [등록].
 // 원문 메모는 고를 때만. 확인 안 된 상대가 보낸 글은 옮기지 않는다
 if(m.text!=null&&!m.text.startsWith(SHARE)&&(m.outgoing||m.trusted)){
  if(ms.todoAt===m.id)d.append(todoForm(m));
  else if(ms.todoDone?.msg===m.id){const s=el('small','msg-todo-done',VaderI18n.word('할 일에 넣었어요'));s.append(' ',btn('보기','todoView','text-button',{card:ms.todoDone.card}));d.append(s);}
  else d.append(btn('할 일로','toTodo','text-button msg-to-todo',{id:m.id}));
 }
 return d;
}
function todoForm(m){
 const f=el('form','msg-todo-form'),t=el('input');t.id='msgTodoTitle';t.maxLength=200;t.value=ms.todoTitle;t.required=true;t.setAttribute('aria-label',VaderI18n.word('할 일 제목'));t.dataset.raw='';
 t.oninput=()=>{ms.todoTitle=t.value;};
 const keep=el('label','msg-todo-keep'),c=el('input');c.type='checkbox';c.checked=ms.todoKeep;c.onchange=()=>{ms.todoKeep=c.checked;};keep.append(c,' ',VaderI18n.word('원문도 메모로 남기기'));
 const ok=el('button','button primary',VaderI18n.word('등록'));ok.type='submit';ok.disabled=!!ms.todoBusy;
 const row=el('div','msg-todo-row');row.append(keep,btn('취소','todoCancel','text-button'),ok);
 f.append(t,row);
 f.onsubmit=async e=>{e.preventDefault();if(ms.todoBusy)return;const ep=ms.epoch,id=m.id;ms.todoBusy=true;ok.disabled=true;
  try{const card=await call('todo_add',{title:ms.todoTitle,note:ms.todoKeep?m.text:''});if(ep!==ms.epoch)return;ms.todoAt=null;ms.todoDone={msg:id,card:card.id};draw();$('[data-m="todoView"]',stream)?.focus({preventScroll:true});}
  catch(e){}finally{ms.todoBusy=false;if($('.msg-todo-form button[type=submit]',stream))$('.msg-todo-form button[type=submit]',stream).disabled=false;}};
 f.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();todoClose();}});
 return f;
}
function todoClose(){const id=ms.todoAt;ms.todoAt=null;draw();$('[data-m="toTodo"][data-id="'+id+'"]',stream)?.focus({preventScroll:true});
}
function syncCompose(){
 if(ms.room){const r=roomOf(ms.room),ok=r?.state==='joined'&&!ms.busy;input.disabled=!ok;send.disabled=!ok;photoBtn.disabled=!ok;input.placeholder=ok?'메시지':'';return;}
 const f=ms.peer&&friend(ms.peer),ok=!!f&&f.state==='accepted'&&f.verified&&!ms.busy;
 input.disabled=!ok;send.disabled=!ok;photoBtn.disabled=!ok;
 input.placeholder=!f||f.state!=='accepted'?'':!f.verified?'안전 번호 확인 후 보낼 수 있어요':'메시지';
}
function merge(m){const i=ms.history.findIndex(x=>x.id===m.id);if(i<0)ms.history.push(m);else ms.history[i]=m;}

// ── 동작 ──
async function call(method,args){try{return await api(method,args);}catch(e){status(e.message,true);throw e;}}
// 친구 목록을 새로 받는다. 열린 대화 상대의 관계·신원이 바뀌었으면 번호를 버리고 대화를 다시 그린다 (codex1 3d P2-1).
async function loadFriends(list){
 const key=f=>f?[f.state,f.ready,f.verified,f.changed].join():'';
 const before=key(ms.peer&&friend(ms.peer));
 ms.friends=list||await api('messenger_friends');ms.groups=await api('messenger_groups').catch(()=>ms.groups);
 ms.rooms=(await api('messenger_rooms').catch(()=>ms.rooms))||[];publish();
 if(box.hidden)return;
 if(ms.room)return draw();
 if(!ms.peer)return draw();
 if(key(friend(ms.peer))!==before){ms.safety=null;await refreshTalk(ms.epoch);}
}
async function loadRooms(){try{ms.rooms=(await api('messenger_rooms'))||[];publish();if(!box.hidden&&!ms.peer)draw();}catch(e){}}
async function findHandle(h){
 h=String(h).trim();if(!h)return;
 try{ms.found=await call('messenger_find',{handle:h});draw();($('[data-m="request"]',stream)||$('#msgFind')).focus();}catch(e){}
}
async function act(b){
 const m=b.dataset.m,id=b.dataset.id||ms.peer;
 if(m==='open')return show(id);
 if(m==='tab'){ms.tab=b.dataset.tab;ms.making=false;draw();return $('.msg-tab[aria-selected="true"]',stream)?.focus();}
 if(m==='tool'){const k=b.dataset.tool;ms.tool=ms.tool===k?null:k;if(ms.tool!=='search')ms.q='';if(ms.tool!=='find')ms.found=null;draw();
  return ($(ms.tool==='search'?'#msgSearch':ms.tool==='find'?'#msgFind':'.msg-tool[data-tool="'+k+'"]',stream))?.focus();}
 if(m==='roomOpen')return showRoom(b.dataset.room);
 if(m==='roomNew'){ms.making=!ms.making;ms.pick=new Set();draw();return;}
 if(m==='roomCreate'){if(!ms.pick.size)return;
  try{const got=await call('messenger_room_create',{account_ids:[...ms.pick],name:$('#roomName')?.value||''});ms.rooms=got.rooms;ms.making=false;ms.pick=new Set();publish();
   status('방을 만들었어요. 초대한 친구가 수락하면 함께 이야기할 수 있어요.');await showRoom(got.id);}catch(e){}return;}
 if(m==='roomAccept'||m==='roomDecline'){try{ms.rooms=await call(m==='roomAccept'?'messenger_room_accept':'messenger_room_decline',{room:b.dataset.room});publish();
   if(m==='roomAccept')return showRoom(b.dataset.room);draw();}catch(e){}return;}
 if(m==='roomInvite'){const who=$('#roomInvitePick')?.value;if(!who)return;
  try{ms.rooms=await call('messenger_room_invite',{room:b.dataset.room,account_ids:[who]});publish();draw();status('초대했어요. 수락하면 방에 들어와요.');}catch(e){}return;}
 if(m==='roomKick'||m==='roomLeave'){const key=m+':'+(b.dataset.id||b.dataset.room);
  if(ms.armed!==key){ms.armed=key;const was=b.textContent;b.textContent=m==='roomLeave'?'한 번 더 누르면 나가요 (기록은 남아요)':'한 번 더 누르면 내보내요';setTimeout(()=>{if(ms.armed===key){ms.armed=null;b.textContent=was;}},4000);return;}
  ms.armed=null;
  try{ms.rooms=await call(m==='roomLeave'?'messenger_room_leave':'messenger_room_remove',m==='roomLeave'?{room:b.dataset.room}:{room:b.dataset.room,account_id:b.dataset.id});publish();
   if(m==='roomLeave'){leave();ms.room=null;status('방에서 나왔어요');}draw();}catch(e){}return;}
 if(m==='roomResend'){const ep=ms.epoch;try{const got=await call('messenger_room_resend',{message_id:b.dataset.id});if(ep===ms.epoch){ms.history=ms.history.filter(x=>x.id!==b.dataset.id);merge(got);draw();}}catch(e){}return;}
 if(m==='groupKick'){const f=friend(b.dataset.id);try{await call('messenger_group_assign',{account_id:b.dataset.id,gid:''});ms.groupShown=b.dataset.gid;await loadFriends();status(VaderI18n.t('@{0} 님을 그룹에서 뺐어요',f?.handle||''),false,true);}catch(e){}return;}
 if(m==='groupRename'){ms.renaming=b.dataset.gid;return draw();}
 if(m==='groupRenameCancel'){ms.renaming=null;return draw();}
 if(m==='groupDelete'){const g=ms.groups.find(x=>x.id===b.dataset.gid);if(!g)return;
  if(ms.armed!=='del:'+g.id){ms.armed='del:'+g.id;b.textContent='한 번 더 누르면 지워요';setTimeout(()=>{if(ms.armed==='del:'+g.id){ms.armed=null;b.textContent='지우기';}},4000);return;}
  ms.armed=null;try{ms.groups=await call('messenger_group_delete',{gid:g.id});await loadFriends();status(VaderI18n.t('{0} 그룹을 지웠어요. 친구 관계는 그대로예요.',g.name),false,true);}catch(e){}return;}
 if(m==='retry'){ms.state=null;ms.error=null;draw();return tick();}
 if(m==='join')return openJoin();
 if(m==='shotSend')return sendShots();
 if(m==='shotCancel')return dropShots();
 if(m==='shotRemove'){const s=ms.shots.splice(Number(b.dataset.i),1)[0];if(s)api('messenger_drop_image',{token:s.token}).catch(()=>{});return drawShots();}
 if(m==='move'){
  if(ms.armed!=='move'){ms.armed='move';b.textContent='한 번 더 누르면 옮겨요 (지난 대화·안 받은 메시지는 오지 않아요)';setTimeout(()=>{if(ms.armed==='move'){ms.armed=null;b.textContent='이 PC 로 메신저 옮기기';}},6000);return;}
  ms.armed=null;b.disabled=true;
  try{const c=await call('messenger_move');ms.state=c.state;ms.error=null;if(ms.handle!==(c.handle||null)){ms.handle=c.handle||null;loadSeen();}
   if(c.state==='ready'){await loadFriends();status('메신저를 이 PC 로 옮겼어요. 친구와 안전 번호를 다시 확인해 주세요.',false,true);}draw();}
  catch(e){b.disabled=false;}
  return;}
 if(m==='safety'){const peer=ms.peer,ep=ms.epoch;try{const s=await api('messenger_safety',{account_id:peer});if(ep===ms.epoch){ms.safety={peer,number:s.number,open:true};draw();}}catch(e){status(e.message,true);}return;}
 if(m==='safetyClose'){ms.safety=null;return draw();}
 // 메신저를 닫고 할 일 화면이 준비되면 입력칸에 포커스만 — 본문은 옮기지 않고, 이미 적어 둔 초안도 지우지 않는다 (codex1 next4 ④)
 if(m==='toTodo'){const msg=ms.history.find(x=>x.id===b.dataset.id);if(!msg)return;
  ms.todoAt=msg.id;ms.todoDone=null;ms.todoKeep=false;ms.todoTitle=(msg.text.split('\n').map(s=>s.trim()).find(Boolean)||'').slice(0,200);
  draw();const t=$('#msgTodoTitle',stream);if(t){t.focus();t.select();}return;}
 if(m==='todoCancel')return todoClose();
 if(m==='jumpEnd'){ms.follow=true;jump.hidden=true;toEnd();return;}
 if(m==='todoView'){open(false,false);window.VaderUI?.openTodo(b.dataset.card);return;}
 if(m==='assistRetry'){ms.assist=null;return draw();}
 if(m==='assistRecv'||m==='assistRecvOff'){const on=m==='assistRecv'&&b.getAttribute('aria-checked')!=='true',ep=ms.epoch,seq=ms.assistSeq;
  // 누른 대화·순번을 붙잡는다 — 그 사이 다른 대화로 옮겼으면 이 응답은 지금 스위치에 넣지 않는다 (codex1 next4 회신 4 #3)
  try{const got=await call('messenger_assist_recv_set',{account_id:b.dataset.conv.slice(3),on});if(ep!==ms.epoch||seq!==ms.assistSeq)return;ms.assistRecv=got;draw();$('.msg-assist-switch[data-m=assistRecv]',stream)?.focus();
   status(got?.pending?'끄는 중이에요 · 서버에 닿으면 상대 쪽에서도 꺼져요':got?.mine?'받은 글도 켰어요. 상대도 켜야 받은 글이 가요.':'받은 글은 이제 안 가요.',!!got?.pending,true);}catch(e){}return;}   // 문구는 요청이 아니라 확정된 응답값으로
 // 답장 초안 — 누른 대화·그때의 입력을 붙잡고, 답이 올 때 대화가 바뀌었거나 새로 적은 글이 있으면 넣지 않는다. 보내기는 사람이
 if(m==='replyDraft'){const ep=ms.epoch,was=input.value;if(was.trim()){status('입력칸에 적은 글이 있어요. 비운 뒤 다시 눌러 주세요.',true);input.focus();return;}status('초안을 쓰는 중…');
  try{const got=await api('assist_reply_draft',{account_id:b.dataset.conv.slice(3)});
   if(ep!==ms.epoch)return;if(input.value!==was){status('새로 적은 글이 있어 초안을 넣지 않았어요.',true);return;}
   input.value=got.draft;input.focus();syncCompose();status('초안을 넣었어요 · 고친 뒤 직접 보내세요');}
  catch(e){if(ep===ms.epoch)status(e.message,true);}return;}
 if(m==='assist'){const on=b.getAttribute('aria-checked')!=='true',ep=ms.epoch,seq=ms.assistSeq;try{const got=await call('messenger_assist_set',{conv:b.dataset.conv,on});if(ep!==ms.epoch||seq!==ms.assistSeq)return;ms.assist=Array.isArray(got)?got:[];
   if(b.dataset.conv.startsWith('dm:')){api('messenger_assist_recv',{account_id:b.dataset.conv.slice(3)}).then(rv=>{if(ep===ms.epoch&&seq===ms.assistSeq){ms.assistRecv=rv;draw();}}).catch(()=>{});}
   draw();$('.msg-assist-switch',stream)?.focus();status(on?'켰어요. 이제부터 보내는 내 글만 비서에게 가요.':'껐어요. 다음 묻기부터 이 대화의 글은 안 가요.',false,true);}catch(e){}return;}
 if(m==='verify'){
  // 화면에 그린 그 상대·그 번호로만 확인한다
  if(!b.dataset.number||id!==ms.peer)return;
  try{await call('messenger_verify',{account_id:id,number:b.dataset.number});ms.safety=null;await loadFriends();if(id===ms.peer){draw();input.focus();status('안전 번호를 확인했어요. 이제 보낼 수 있어요.');}}
  catch(e){ms.safety=null;await loadFriends().catch(()=>{});await refreshTalk(ms.epoch);}
  return;}
 if(m==='remove'||m==='block'){
  const f=friend(id),inTalk=!!b.closest('#msgMore');
  if(inTalk&&ms.armed!==m){ms.armed=m;b.textContent=m==='block'?'한 번 더 누르면 차단 (목록에서 풀 수 있어요)':'한 번 더 누르면 끊어요';
   setTimeout(()=>{if(ms.armed===m){ms.armed=null;b.textContent=m==='block'?'차단':'친구 끊기';}},4000);return;}
  ms.armed=null;
  try{const list=await call(m==='block'?'messenger_block':'messenger_friend',{account_id:id,op:m==='block'?'block':'remove'});
   if(ms.peer===id){leave();ms.peer=null;}await loadFriends(list);draw();status(m==='block'?'@'+(f?.handle||'')+' 님을 차단했어요. 목록의 차단에서 풀 수 있어요.':'친구를 끊었어요');}catch(e){}
  return;}
 if(m==='unblock'){try{await loadFriends(await call('messenger_block',{account_id:id,op:'unblock'}));draw();status('차단을 풀었어요. 다시 친구가 되려면 요청을 보내세요.');}catch(e){}return;}
 if(m==='request'||m==='accept'){
  try{const list=await call('messenger_friend',{account_id:id,op:m});ms.found=null;await loadFriends(list);draw();status(m==='request'?'요청을 보냈어요':'친구가 됐어요');}catch(e){}
 }
}
async function say(){
 const peer=ms.peer,room=ms.room,key=draftKey(),ep=ms.epoch,text=input.value.trim();if(!text||ms.busy||!(peer||room))return;
 ms.busy=true;syncCompose();
 try{const m=room?await api('messenger_room_send',{room,text}):await api('messenger_send',{account_id:peer,text});
  drafts[key]='';
  if(ep===ms.epoch){if(input.value.trim()===text)input.value='';ms.follow=true;merge(m);draw();input.focus();}
 }catch(e){if(ep===ms.epoch)status(e.message,true);}
 finally{ms.busy=false;syncCompose();}
}

// ── 받아 오기: 한 번에 하나, 5초마다, 실패하면 1분까지 늘린다 (codex1 3d P2-2) ──
function tick(){
 if(running)return running;
 clearTimeout(timer);
 running=(async()=>{
  if(document.hidden||window.vaderTray)return;   // 트레이에 숨은 동안은 코어가 받아 알린다 (host._watch_messenger)
  try{
   if(ms.state!=='ready'){
    const c=await api('messenger_connect');ms.state=c.state;ms.error=null;
    if(ms.handle!==(c.handle||null)){ms.handle=c.handle||null;loadSeen();}
    if(c.state==='ready')await loadFriends();else publish();
    if(!box.hidden&&!ms.peer)draw();
   }
   if(ms.state==='ready'){
    const r=await api('messenger_sync');ticks++;
    if(r.new?.length)alertNew(r.new);
    if(r.received||ticks%6===0)await loadFriends();
    if((ms.peer||ms.room)&&!box.hidden&&(r.received||r.images||ticks%6===0||ms.history.some(m=>m.state==='queued')))await refreshTalk(ms.epoch);
   }
   delay=5000;
  }catch(e){
   delay=Math.min(delay*2,60000);ms.error=e.message;
   // 연결된 줄 알았는데 실패했다 — 다음 번에 connect 부터 (다시 묶기·해제 감지). 기기를 지우는 판단은 코어가 서버 상태로만 한다.
   ms.state=ms.state==='ready'?null:'off';publish();
   if(!box.hidden){if(ms.peer)status('메신저에 연결하지 못했어요 · '+e.message,true);else draw();}
  }
 })().finally(()=>{running=null;timer=setTimeout(tick,ms.state==='ready'?delay:ms.state==null?Math.min(delay,15000):60000);});
 return running;
}

toggle.onclick=()=>open(box.hidden);
$('#msgClose').onclick=()=>open(false);
back.onclick=()=>{leave();ms.peer=null;ms.room=null;input.value='';draw();($('#msgFind')||stream).focus();};
box.addEventListener('click',e=>{const b=e.target.closest('[data-m]');if(!b||b.disabled)return;b.disabled=true;Promise.resolve(act(b)).finally(()=>{b.disabled=false;syncCompose();});});
form.onsubmit=e=>{e.preventDefault();say();};
input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();say();}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!box.hidden&&ms.tool&&!ms.peer&&!ms.room){e.preventDefault();e.stopImmediatePropagation();const k=ms.tool;ms.tool=null;ms.q='';ms.found=null;draw();$('.msg-tool[data-tool="'+k+'"]',stream)?.focus();}},true);
// 안 보이는(최소화) 동안은 코어가 받아 알린다 — 화면은 받기를 멈추고 알린다. 다시 보이면 받아 둔 것을 목록·대화에
document.addEventListener('visibilitychange',()=>{api('page_hidden',{hidden:document.hidden}).catch(()=>{});if(!document.hidden)wake();});
const start=()=>tick();
VaderI18n.ready.then(start);
// 트레이에서 다시 열면: 숨은 동안 코어가 받아 둔 메시지를 친구 목록·대화에 바로 보인다
const wake=async()=>{await tick();if(ms.state==='ready')await loadFriends().catch(()=>{});if((ms.peer||ms.room)&&!box.hidden)refreshTalk(ms.epoch);};
// 새 글 알림 (카톡처럼, 마스터 2026-12-04) — 그 대화를 보고 있으면 조용히, 앱이 앞이면 앱 안에, 다른 앱이 앞이면 Windows 알림.
// 받은 글은 한 번의 sync 에서만 새 글이라 화면·트레이가 겹쳐 알리지 않는다
const pop=document.createElement('button');pop.type='button';pop.className='msg-pop';pop.hidden=true;document.body.append(pop);
let popTimer=0;
pop.onclick=()=>{pop.hidden=true;openConv(pop.dataset.conv,pop.dataset.owner);};
function alertNew(list){
 const here=ms.room?'room:'+ms.room:ms.peer?'dm:'+ms.peer:null,front=document.hasFocus()&&!document.hidden;
 const rest=list.filter(a=>!(front&&!box.hidden&&a.conv===here));if(!rest.length)return;
 if(!front){api('messenger_alert',{items:rest}).catch(()=>{});return;}
 const a=rest[rest.length-1],more=rest.filter(x=>x.conv===a.conv).length-1;
 pop.textContent='';pop.dataset.conv=a.conv;pop.dataset.owner=a.owner||'';
 const h=el('strong','',a.room||a.who),t=el('span','',(a.room?a.who+': ':'')+a.text+(more?' (+'+more+')':''));h.dataset.raw='';t.dataset.raw='';pop.append(h,t);
 pop.setAttribute('aria-label',VaderI18n.word('새 메시지')+' · '+(a.room||a.who));pop.hidden=false;
 clearTimeout(popTimer);popTimer=setTimeout(()=>{pop.hidden=true;},6000);
}
// 알림을 누르면 — 지금 계정의 친구·방일 때만 연다 (계정을 바꿨으면 열지 않는다)
async function openConv(conv,owner){
 let ok=typeof conv==='string'&&typeof owner==='string',rooms=null;
 if(ok){await tick();ok=ms.state==='ready';}                                           // 재연결 결과를 기다린다 (codex1 회신 3 #2)
 if(ok)ok=await api('messenger_me').then(me=>me===owner,()=>false);                     // 띄운 계정이 지금 계정
 if(ok)ok=await loadFriends().then(()=>true,()=>false);                                 // 못 받았으면 옛 목록으로 열지 않는다
 if(ok&&conv.startsWith('room:')){rooms=await api('messenger_rooms').then(r=>r||[],()=>null);if(rooms){ms.rooms=rooms;publish();}}   // 방은 이번에 받은 목록으로만 (회신 3 #1)
 const room=rooms&&rooms.find(r=>r.id===conv.slice(5))?.state==='joined'?conv.slice(5):null,
  peer=ok&&conv.startsWith('dm:')&&['accepted','ended'].includes(friend(conv.slice(3))?.state)?conv.slice(3):null;   // 목록과 같은 판정 — 차단·끊은 상대는 열지 않는다 (회신 4)
 if(room)return showRoom(room);
 if(peer)return show(peer);
 leave();ms.peer=null;ms.room=null;input.value='';open(true);   // 다른 계정의 알림·나간 방·연결 실패 — 고른 대화 없이 목록
}
window.VaderMessenger={show,showRoom,wake,openConv,alertNew,
 receiveDrop:paths=>{const at=ms.dropAt;ms.dropAt=0;if(!at||Date.now()-at>10000)return false;addPhotos(paths);return true;},close:()=>{if(!box.hidden)open(false,false);},
 aiChanged:()=>{ms.assist=null;ms.assistSeq=(ms.assistSeq||0)+1;if(!box.hidden&&(ms.peer||ms.room))draw();}};   // 기본 AI 가 바뀌었다 — 스위치의 '보낼 곳' 을 다시 읽는다 (codex1 회신 2 #4)
})();
