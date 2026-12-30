// The session is an HttpOnly cookie. Hiding screens here is cosmetic: the server checks every request.
// All server and user text is added with textContent, never innerHTML.
const $=id=>document.getElementById(id);
const el=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node};
const icon=name=>{const node=el('i');node.dataset.lucide=name;return node};
const drawIcons=()=>window.lucide&&lucide.createIcons();
const button=(name,label,onClick,className='btn small')=>{const b=el('button',className);b.type='button';b.append(icon(name),el('span','',label));b.onclick=onClick;return b};
const empty=text=>{const box=el('div','empty');box.append(icon('inbox'),el('p','',text));return box};
const when=value=>new Date(value).toLocaleString();
// crypto.randomUUID only exists on HTTPS and localhost.
const newId=()=>crypto.randomUUID?crypto.randomUUID():
  '10000000-1000-4000-8000-100000000000'.replace(/[018]/g,c=>(c^crypto.getRandomValues(new Uint8Array(1))[0]&15>>c/4).toString(16));

let me=null,busy=false,retryKey=null;
let conversationId=sessionStorage.getItem('atlas_conversation_id')||newId();
sessionStorage.setItem('atlas_conversation_id',conversationId);

let toastTimer;
function toast(message,type=''){
  const box=$('toast');box.replaceChildren(icon(type==='error'?'circle-alert':'circle-check'),el('span','',message));box.className='show '+type;drawIcons();
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.className='',4500);
}

async function api(path,{body,headers,...options}={}){
  const res=await fetch(path,{...options,body:body&&JSON.stringify(body),
    headers:{'Content-Type':'application/json','X-Requested-With':'atlas',...headers}});
  const data=await res.json().catch(()=>({}));
  if(!res.ok){
    if(res.status===401&&me)showAuth();
    const detail=Array.isArray(data.detail)?data.detail.map(d=>d.msg).join('; '):data.detail;
    throw Error(detail||`Request failed (${res.status})`);
  }
  return data;
}
// Run an action from a button, reporting any error.
async function attempt(control,action){
  if(control)control.disabled=true;
  try{await action()}catch(e){toast(e.message,'error')}finally{if(control)control.disabled=false}
}
function ask(title,text){
  const box=$('confirmBox');$('confirmTitle').textContent=title;$('confirmText').textContent=text;box.returnValue='';box.showModal();
  return new Promise(resolve=>box.addEventListener('close',()=>resolve(box.returnValue==='yes'),{once:true}));
}

// Stored value and label of who may read a document.
const AUDIENCES=[['hr','HR only'],['it','IT only'],['finance','Finance only'],['all-staff','All departments']];
const departmentOptions=selected=>AUDIENCES.map(([value,label])=>new Option(label,value,false,value===selected));
const audienceName=value=>(AUDIENCES.find(a=>a[0]===value)||[value,value])[1];

/* ---------- navigation ---------- */
const views={chat:['Chat'],documents:['Documents',()=>loadDocuments()],approvals:['Approvals',()=>loadApprovals()],
  users:['Users',()=>loadUsers()],guardrails:['Guardrails',()=>loadGuardrails()],metrics:['Metrics',()=>loadMetrics()]};
let current='chat';
function view(name){
  current=name;
  Object.keys(views).forEach(x=>$(x+'View').classList.toggle('hidden',x!==name));
  document.querySelectorAll('.nav').forEach(b=>b.classList.toggle('active',b.dataset.view===name));
  $('heading').textContent=views[name][0];
  if(views[name][1])attempt(null,views[name][1]).then(drawIcons);
}
document.querySelectorAll('.nav').forEach(b=>b.onclick=()=>view(b.dataset.view));
document.querySelectorAll('.refresh').forEach(b=>b.onclick=()=>view(current));
$('themeToggle').onclick=()=>{
  const theme=document.documentElement.dataset.theme==='dark'?'light':'dark';
  document.documentElement.dataset.theme=theme;localStorage.setItem('atlas_theme',theme);
};

/* ---------- sign in and sign up ---------- */
function authTab(signup){
  $('signupForm').classList.toggle('hidden',!signup);$('loginForm').classList.toggle('hidden',signup);
  $('signUpTab').classList.toggle('active',signup);$('signInTab').classList.toggle('active',!signup);
  $('authMessage').classList.add('hidden');
}
$('signInTab').onclick=()=>authTab(false);$('signUpTab').onclick=()=>authTab(true);
function authMessage(text){$('authMessage').textContent=text;$('authMessage').classList.remove('hidden')}
function formData(form){return Object.fromEntries(new FormData(form))}
$('loginForm').onsubmit=async e=>{
  e.preventDefault();$('authMessage').classList.add('hidden');
  try{const user=await api('/api/auth/login',{method:'POST',body:formData(e.target)});e.target.reset();start(user)}
  catch(err){authMessage(err.message)}
};
$('signupForm').onsubmit=async e=>{
  e.preventDefault();
  try{const r=await api('/api/auth/signup',{method:'POST',body:formData(e.target)});e.target.reset();authTab(false);authMessage(r.message)}
  catch(err){authMessage(err.message)}
};
function showAuth(){
  me=null;resetChat();['docs','userRows','eventRows'].forEach(id=>$(id).replaceChildren());
  document.querySelectorAll('dialog[open]').forEach(d=>d.close());
  $('shell').classList.add('hidden');$('authView').classList.remove('hidden');drawIcons();
}
function start(user){
  // A different person on this browser starts a new conversation.
  if(sessionStorage.getItem('atlas_user')!==user.email){
    conversationId=newId();sessionStorage.setItem('atlas_conversation_id',conversationId);
    sessionStorage.setItem('atlas_user',user.email);
  }
  me=user;
  $('authView').classList.add('hidden');$('shell').classList.remove('hidden');
  $('whoName').textContent=user.name;$('whoRole').textContent=`${user.department} · ${user.admin?'Admin':'Employee'}`;
  $('avatar').textContent=user.name.slice(0,1).toUpperCase();
  $('greeting').textContent=`Hi ${user.name.split(' ')[0]}, what can I help you with?`;
  document.querySelectorAll('.admin-only').forEach(n=>n.classList.toggle('hidden',!user.admin));
  view('chat');restoreConversation();
  if(user.admin){
    $('audience').replaceChildren(new Option('Choose a department…',''),...departmentOptions());
    refreshPending();
  }
  drawIcons();
}
$('logout').onclick=async()=>{await attempt(null,()=>api('/api/auth/logout',{method:'POST'}));showAuth()};

/* ---------- chat ---------- */
const scrollDown=()=>$('chatScroll').scrollTo({top:$('chatScroll').scrollHeight,behavior:'smooth'});
function inline(node,text){
  text.split(/(\*\*[^*]+\*\*)/).forEach(part=>{
    if(/^\*\*[^*]+\*\*$/.test(part))node.append(el('strong','',part.slice(2,-2)));else node.append(part);
  });
}
function format(target,text){
  let list=null;
  text.split('\n').forEach(line=>{
    const item=line.match(/^\s*([-*•]|\d+\.)\s+(.*)$/);
    if(item){
      const tag=/\d/.test(item[1])?'OL':'UL';
      if(!list||list.tagName!==tag){list=el(tag.toLowerCase());target.append(list)}
      const li=el('li');inline(li,item[2]);list.append(li);return;
    }
    list=null;
    if(line.trim()){const p=el('p');inline(p,line.replace(/^#+\s*/,''));target.append(p)}
  });
}
function addTurn(role){
  $('hero').classList.add('hidden');
  const turn=el('div','turn '+role),bubble=el('div','bubble');
  if(role==='assistant'){const mark=el('span','mark');mark.append(icon('sparkles'));turn.append(mark)}
  turn.append(bubble);$('messages').append(turn);
  return bubble;
}
function addMessage(content,role,result={},live=false){
  const bubble=addTurn(role),sources=result.sources||[];
  if(result.status==='warning'||result.status==='denied')bubble.classList.add(result.status);
  if(role==='user')bubble.textContent=content;else format(bubble,content);
  if(sources.length){
    const wrap=el('div','sources');
    sources.forEach(s=>{
      const details=el('details');
      details.append(el('summary','',`[${s.index}] ${s.title} · page ${s.page}${s.section?' · '+s.section:''}`),el('p','',s.excerpt));
      wrap.append(details);
    });
    bubble.append(wrap);
  }
  if(live&&result.status==='needs_confirmation')bubble.append(confirmation(result.action_id));
  if(live&&sources.length){
    const actions=el('div','actions');
    const like=button('thumbs-up','Helpful',()=>attempt(like,async()=>{await api('/api/feedback',{method:'POST',body:{rating:1}});toast('Feedback saved')}));
    actions.append(like);bubble.append(actions);
  }
  drawIcons();scrollDown();
  return bubble;
}
function confirmation(actionId){
  const actions=el('div','actions');
  const decide=confirmed=>async()=>{
    actions.querySelectorAll('button').forEach(b=>b.disabled=true);
    try{
      const r=await api(`/api/actions/${actionId}/decision`,{method:'POST',body:{confirmed}});
      actions.remove();addMessage(r.answer,'assistant',r);
    }catch(e){toast(e.message,'error');actions.querySelectorAll('button').forEach(b=>b.disabled=false)}
  };
  actions.append(button('check','Confirm',decide(true),'btn small good'),button('x','Cancel',decide(false),'btn small bad'));
  return actions;
}
function autoGrow(){const box=$('question');box.style.height='auto';box.style.height=Math.min(box.scrollHeight,160)+'px'}
$('question').oninput=autoGrow;
$('question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('chatForm').requestSubmit()}};
$('chatForm').onsubmit=async e=>{
  e.preventDefault();
  const question=$('question').value.trim();
  if(busy||!question)return;
  if(question.length<3){toast('Please type at least 3 characters','error');return}
  busy=true;$('send').disabled=true;
  addMessage(question,'user');$('question').value='';autoGrow();
  const typing=addTurn('assistant');typing.append(el('div','typing','Thinking…'));drawIcons();scrollDown();
  const key=retryKey||newId();retryKey=null;
  try{
    const r=await api('/api/chat',{method:'POST',headers:{'Idempotency-Key':key},body:{question,conversation_id:conversationId}});
    typing.parentElement.remove();addMessage(r.answer,'assistant',r,true);
  }catch(err){
    typing.replaceChildren(el('p','',err.message),button('rotate-ccw','Try again',()=>{
      if(busy)return;
      typing.parentElement.previousElementSibling.remove();typing.parentElement.remove();
      $('question').value=question;retryKey=key;$('chatForm').requestSubmit();
    }));
    typing.classList.add('error');drawIcons();
  }finally{busy=false;$('send').disabled=false;$('question').focus()}
};
function resetChat(){$('messages').replaceChildren();$('hero').classList.remove('hidden')}
async function restoreConversation(){
  const id=conversationId;resetChat();
  try{
    const r=await api(`/api/conversations/${id}/messages`);
    if(id===conversationId)r.messages.forEach(m=>addMessage(m.content,m.role));
  }catch(e){console.warn('Could not restore the conversation:',e.message)}
}
$('newChat').onclick=()=>{conversationId=newId();sessionStorage.setItem('atlas_conversation_id',conversationId);resetChat();view('chat');$('question').focus()};
document.querySelectorAll('[data-q]').forEach(b=>b.onclick=()=>{$('question').value=b.dataset.q;autoGrow();$('chatForm').requestSubmit()});

/* ---------- shared cards ---------- */
function record(title,detail,...controls){
  const card=el('div','card record'),text=el('div'),side=el('div','actions');
  text.append(el('strong','',title),el('small','',detail));side.append(...controls);card.append(text,side);
  return card;
}
function fill(id,nodes,message){$(id).replaceChildren(...(nodes.length?nodes:[empty(message)]))}
const badge=status=>el('span','badge '+status,status.replaceAll('_',' '));

/* ---------- documents (admin) ---------- */
let replacing=null,uploading=false;
function postFile(url,fields,file,onProgress){
  return new Promise((resolve,reject)=>{
    const form=new FormData();
    Object.entries(fields).forEach(([k,v])=>form.append(k,v));
    form.append('file',file); // S3 requires the file last
    const xhr=new XMLHttpRequest();xhr.open('POST',url);
    xhr.upload.onprogress=e=>{if(e.lengthComputable)onProgress(Math.round(100*e.loaded/e.total))};
    xhr.onload=()=>xhr.status<300?resolve():reject(Error('S3 upload failed'));
    xhr.onerror=()=>reject(Error('Could not reach S3. Check that the bucket CORS rules allow POST.'));
    xhr.send(form);
  });
}
async function uploadFile(file){
  const replaces=replacing;replacing=null;
  if(uploading||!file)return;
  if(!replaces&&!$('audience').value){toast('Choose which department can read this document first','error');$('file').value='';return}
  if(!/\.(pdf|docx|txt|md)$/i.test(file.name)){toast('Allowed types: PDF, DOCX, TXT, MD','error');return}
  if(file.size>10485760){toast('Maximum file size is 10 MB','error');return}
  uploading=true;const status=$('uploadStatus');status.classList.remove('hidden');
  try{
    status.textContent=`Preparing ${file.name}…`;
    const r=await api('/api/documents/uploads',{method:'POST',headers:{'Idempotency-Key':newId()},body:{filename:file.name,audience:$('audience').value||'all-staff',replaces}});
    await postFile(r.upload_url,r.fields,file,p=>status.textContent=`Uploading ${file.name}: ${p}%`);
    await api(`/api/documents/${r.document_id}/complete`,{method:'POST'});
    status.textContent=`${file.name} is being indexed. Refresh in a moment, then publish it.`;
  }catch(err){status.textContent=`Upload failed: ${err.message}`}
  finally{uploading=false;$('file').value='';await attempt(null,loadDocuments)}
}
$('file').onchange=()=>uploadFile($('file').files[0]);
$('file').onclick=e=>{if(e.isTrusted)replacing=null};
['dragenter','dragover','dragleave','drop'].forEach(type=>$('dropzone').addEventListener(type,e=>{
  e.preventDefault();$('dropzone').classList.toggle('over',type==='dragenter'||type==='dragover');
  if(type==='drop'){replacing=null;uploadFile(e.dataTransfer.files[0])}
}));
['dragover','drop'].forEach(type=>window.addEventListener(type,e=>e.preventDefault()));

async function preview(d){
  const r=await api(`/api/documents/${d.id}/preview`);
  $('previewTitle').textContent=d.title;
  $('previewBody').replaceChildren(...r.chunks.map(c=>{const box=el('div','card');box.append(el('strong','',`Page ${c.page} · ${c.section}`),el('p','',c.content));return box}));
  $('previewBox').showModal();
}
function publishButton(d,reload){
  return button('check','Publish',e=>attempt(e.currentTarget,async()=>{await api(`/api/documents/${d.id}/publish`,{method:'POST'});toast('Published');await reload()}),'btn small good');
}
async function loadDocuments(){
  const {documents}=await api('/api/documents');
  fill('docs',documents.map(d=>{
    const audience=el('select','compact');
    audience.append(...departmentOptions(d.allowed_groups[0]));
    audience.onchange=()=>attempt(audience,async()=>{await api(`/api/documents/${d.id}/audience`,{method:'POST',body:{audience:audience.value}});toast('Audience updated')});
    const controls=[badge(d.status),audience];
    if(['review','published'].includes(d.status))controls.push(button('eye','Read',e=>attempt(e.currentTarget,()=>preview(d))));
    if(d.status==='review')controls.push(publishButton(d,loadDocuments));
    if(d.status==='published')controls.push(button('upload','New version',()=>{replacing=d.id;$('file').click()}));
    if(['failed','pending'].includes(d.status))controls.push(button('rotate-ccw','Retry',e=>attempt(e.currentTarget,async()=>{await api(`/api/documents/${d.id}/complete`,{method:'POST'});await loadDocuments()})));
    controls.push(button('trash-2','Delete',async e=>{
      const control=e.currentTarget;
      if(!await ask(`Delete "${d.title}"?`,'The file is removed from S3 and from search. This cannot be undone.'))return;
      attempt(control,async()=>{await api(`/api/documents/${d.id}`,{method:'DELETE'});toast('Deleted');await loadDocuments()});
    },'btn small bad'));
    const note=d.warnings?` · ⚠ ${d.warnings}`:'';
    return record(d.title,`Version ${d.current_version} · ${when(d.created_at)}${note}`,...controls);
  }),'No documents yet. Upload one above.');
  drawIcons();
}

/* ---------- approvals (admin) ---------- */
function showPending(data){
  const count=data.signups.length+data.documents.length+data.leave.length;
  $('pendingCount').textContent=count;$('pendingCount').classList.toggle('hidden',!count);
}
async function refreshPending(){try{showPending(await api('/api/admin/approvals'))}catch(e){console.warn(e.message)}}
const decision=(label,iconName,kind,path,method,body)=>button(iconName,label,async e=>{
  const control=e.currentTarget;
  if(!await ask(`${label}?`,'This takes effect immediately.'))return;
  attempt(control,async()=>{await api(path,{method,body});await loadApprovals()});
},'btn small '+kind);
async function loadApprovals(){
  const r=await api('/api/admin/approvals');showPending(r);
  fill('signups',r.signups.map(u=>{
    const department=el('select','compact');
    ['HR','IT','Finance'].forEach(d=>department.append(new Option(d,d,false,d===u.department)));
    const approve=button('check','Approve account',async e=>{
      const control=e.currentTarget;
      if(!await ask(`Approve ${u.name} for ${department.value}?`,`They will be able to read ${department.value} documents.`))return;
      attempt(control,async()=>{await api(`/api/admin/users/${u.id}`,{method:'PATCH',body:{active:true,department:department.value}});await loadApprovals()});
    },'btn small good');
    return record(u.name,`${u.email} · asked for ${u.department} · ${when(u.created_at)}`,department,approve,
      decision('Reject account','x','bad',`/api/admin/users/${u.id}`,'DELETE'));
  }),'No one is waiting.');
  fill('reviews',r.documents.map(d=>record(d.title,`${audienceName(d.allowed_groups[0])}${d.warnings?' · ⚠ '+d.warnings:''}`,
    button('eye','Read',e=>attempt(e.currentTarget,()=>preview(d))),publishButton(d,loadApprovals))),'Nothing to publish.');
  fill('leave',r.leave.map(x=>record(`${x.requester}: ${x.leave_type} leave, ${x.days} day(s)`,`${x.start_date} to ${x.end_date}`,
    decision('Approve leave','check','good',`/api/admin/leave/${x.id}/decision`,'POST',{approve:true}),
    decision('Reject leave','x','bad',`/api/admin/leave/${x.id}/decision`,'POST',{approve:false}))),'No leave requests.');
  fill('tickets',r.tickets.map(t=>record(`#${t.id} ${t.title}`,`${t.requester} · ${t.description||when(t.created_at)}`,
    decision('Close ticket','check','good',`/api/admin/tickets/${t.id}/close`,'POST'))),'No open tickets.');
  drawIcons();
}

/* ---------- users (admin CRUD) ---------- */
let editing=null,userOptions={departments:[],roles:[]};
function openUser(user){
  editing=user;const form=$('userForm');form.reset();
  $('userTitle').textContent=user?'Edit user':'Add user';
  form.department.replaceChildren(...userOptions.departments.map(d=>new Option(d,d)));
  form.role.replaceChildren(...userOptions.roles.map(r=>new Option(r,r)));
  form.email.disabled=!!user;
  $('passwordLabel').textContent=user?'New password (leave empty to keep)':'Password (leave empty to generate one)';
  if(user){form.name.value=user.name;form.email.value=user.email;form.department.value=user.department;form.role.value=user.roles.includes('admin')?'admin':'employee'}
  $('userBox').showModal();
}
$('addUser').onclick=()=>openUser(null);
$('userCancel').onclick=()=>$('userBox').close();
$('userForm').onsubmit=async e=>{
  e.preventDefault();const body=formData(e.target);
  if(!body.password)delete body.password;
  try{
    const email=editing?editing.email:body.email;
    const r=await api(editing?`/api/admin/users/${editing.id}`:'/api/admin/users',{method:editing?'PATCH':'POST',body});
    $('userBox').close();toast('Saved');await loadUsers();
    if(r.password)showPassword(email,r.password);
  }catch(err){toast(err.message,'error')}
};
function showPassword(email,password){
  $('secretEmail').textContent=email;$('secretValue').value=password;$('secretBox').showModal();
}
$('copySecret').onclick=()=>attempt(null,async()=>{
  $('secretValue').select();
  if(navigator.clipboard)await navigator.clipboard.writeText($('secretValue').value);else document.execCommand('copy');
  toast('Password copied');
});
$('secretBox').onclose=()=>{$('secretValue').value=''};
async function loadUsers(){
  const r=await api('/api/admin/users');userOptions=r;
  $('userRows').replaceChildren(...r.users.map(u=>{
    const row=el('tr'),status=u.pending?'pending':u.active?'active':'disabled',controls=el('td','actions');
    const patch=body=>e=>attempt(e.currentTarget,async()=>{await api(`/api/admin/users/${u.id}`,{method:'PATCH',body});await loadUsers()});
    controls.append(button('pencil','Edit',()=>openUser(u)),
      button('key-round','New password',async e=>{
        const control=e.currentTarget;
        if(!await ask(`Reset the password for ${u.name}?`,'They are signed out and the old password stops working.'))return;
        attempt(control,async()=>{const r=await api(`/api/admin/users/${u.id}`,{method:'PATCH',body:{reset_password:true}});showPassword(u.email,r.password)});
      }),
      button(u.active?'ban':'check',u.active?'Disable':'Enable',patch({active:!u.active})),
      button('trash-2','Delete',async e=>{
        const control=e.currentTarget;
        if(!await ask(`Delete ${u.name}?`,'Their chats, tickets and leave records are removed. This cannot be undone.'))return;
        attempt(control,async()=>{await api(`/api/admin/users/${u.id}`,{method:'DELETE'});await loadUsers()});
      },'btn small bad'));
    const state=el('td');state.append(badge(status));
    row.append(el('td','',u.name),el('td','',u.email),el('td','',u.department),el('td','',u.roles.includes('admin')?'Admin':'Employee'),state,controls);
    return row;
  }));
  drawIcons();
}

/* ---------- guardrails and metrics (admin) ---------- */
function stats(id,items){
  if(!items.length){$(id).replaceChildren(el('span','muted','Nothing recorded yet.'));return}
  $(id).replaceChildren(...items.map(([value,label])=>{const card=el('div','card');card.append(el('strong','',value),el('span','',label));return card}));
}
async function loadGuardrails(){
  const r=await api('/api/admin/guardrails');
  $('nemoStatus').textContent=r.nemo_enabled?'NeMo Guardrails is on, together with the built-in rules.':'NeMo Guardrails is off (no GROQ_API_KEY or disabled). Only the built-in rules apply.';
  stats('categories',r.categories.map(c=>[c.total,c.category.replaceAll('_',' ')]));
  stats('people',r.people.map(p=>[p.total,`${p.user_name} (${p.department})`]));
  $('eventRows').replaceChildren(...r.events.map(x=>{
    const row=el('tr'),cell=el('td');cell.append(badge(x.category));
    row.append(el('td','',when(x.created_at)),el('td','',x.user_name),el('td','',x.department),cell,el('td','',x.message));
    return row;
  }));
}
async function loadMetrics(){
  const r=await api('/api/admin/metrics');
  stats('usage',[[r.usage.active_users,'active users'],[r.usage.questions_today,'questions in 24 hours'],[r.usage.warnings_today,'warnings in 24 hours']]);
  stats('docStats',r.documents.map(d=>[d.total,`${d.status} documents`]));
  stats('feedbackStats',r.feedback.map(f=>[f.total,f.rating>0?'helpful':f.rating<0?'not helpful':'neutral']));
}

drawIcons();
api('/api/auth/me').then(start).catch(showAuth);
