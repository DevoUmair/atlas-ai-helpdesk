// Simple single-workspace UI. No login, tokens, or user accounts.
// All server and user text is added with textContent, never innerHTML.
const $=id=>document.getElementById(id);
const el=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node};
// Lucide replaces <i data-lucide> placeholders with SVG icons.
const icon=name=>{const node=el('i');node.dataset.lucide=name;return node};
const drawIcons=()=>window.lucide&&lucide.createIcons();
const button=(name,label,className='btn small')=>{const b=el('button',className);b.type='button';b.append(icon(name),el('span','',label));return b};
const emptyState=(name,text)=>{const box=el('div','empty');box.append(icon(name),el('p','',text));return box};

// crypto.randomUUID only exists on HTTPS and localhost, so build a UUID when it is missing.
const newId=()=>crypto.randomUUID?crypto.randomUUID():
  '10000000-1000-4000-8000-100000000000'.replace(/[018]/g,c=>(c^crypto.getRandomValues(new Uint8Array(1))[0]&15>>c/4).toString(16));

// Single-workspace conversation identifier, not an authentication token.
let conversationId=sessionStorage.getItem('atlas_conversation_id')||newId();
sessionStorage.setItem('atlas_conversation_id',conversationId);

let toastTimer;
function toast(message,type=''){
  const box=$('toast');box.replaceChildren(icon(type==='error'?'circle-alert':'circle-check'),el('span','',message));box.className='show '+type;drawIcons();
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.className='',4000);
}

async function api(path,options={}){
  const res=await fetch(path,{...options,headers:{'Content-Type':'application/json',...(options.headers||{})}});
  const data=await res.json().catch(()=>({}));
  if(!res.ok){
    // FastAPI validation errors (422) return a list instead of a string.
    const detail=Array.isArray(data.detail)?data.detail.map(d=>d.msg).join('; '):data.detail;
    throw Error(detail||`Request failed (${res.status})`);
  }
  return data;
}

/* ---------- navigation and theme ---------- */
const titles={chat:'Chat with your knowledge',docs:'Documents',approval:'Approval requests',admin:'Metrics'};
function view(name){
  Object.keys(titles).forEach(x=>{$(x+'View').classList.toggle('hidden',x!==name);$(x+'Tab').classList.toggle('active',x===name)});
  $('heading').textContent=titles[name];
  if(name==='docs')loadDocs();
  if(name==='admin')loadMetrics();
  if(name==='approval')loadApprovals();
  if(name==='chat')checkDocs();
}
Object.keys(titles).forEach(name=>$(name+'Tab').onclick=()=>view(name));
$('themeToggle').onclick=()=>{
  const theme=document.documentElement.dataset.theme==='dark'?'light':'dark';
  document.documentElement.dataset.theme=theme;localStorage.setItem('atlas_theme',theme);
};

/* ---------- chat ---------- */
let busy=false;
const scrollDown=()=>$('chatScroll').scrollTo({top:$('chatScroll').scrollHeight,behavior:'smooth'});

// Minimal, safe formatting: paragraphs, lists and **bold**.
function inline(node,text){
  text.split(/(\*\*[^*]+\*\*)/).forEach(part=>{
    if(/^\*\*[^*]+\*\*$/.test(part))node.append(el('strong','',part.slice(2,-2)));
    else node.append(part);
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
function addMessage(content,role,sources=[],live=false){
  const bubble=addTurn(role);
  if(role==='user')bubble.textContent=content;else format(bubble,content);
  if(sources.length){
    const wrap=el('div','sources');
    sources.forEach(s=>{
      const details=el('details');
      details.append(el('summary','',`[${s.index}] ${s.title} · page ${s.page}`),el('p','',s.excerpt));
      wrap.append(details);
    });
    bubble.append(wrap);
  }
  if(role==='assistant'&&live){
    const actions=el('div','actions');
    const copy=button('copy','Copy');
    copy.onclick=async()=>{await navigator.clipboard.writeText(content);toast('Answer copied')};
    actions.append(copy);
    if(sources.length){
      const like=button('thumbs-up','Helpful');
      like.onclick=async()=>{like.disabled=true;try{await api('/api/feedback',{method:'POST',body:JSON.stringify({rating:1})});toast('Feedback saved')}catch(e){like.disabled=false;toast(e.message,'error')}};
      actions.append(like);
    }
    bubble.append(actions);
  }
  drawIcons();scrollDown();
  return bubble;
}

function showTyping(){
  const bubble=addTurn('assistant');
  const dots=el('div','typing');dots.append(el('i'),el('i'),el('i'));
  const label=el('span','','Searching your documents…');dots.append(label);bubble.append(dots);
  const timers=[setTimeout(()=>label.textContent='Writing the answer…',2500),
                setTimeout(()=>label.textContent='Still working, please wait…',12000)];
  drawIcons();scrollDown();
  return ()=>{timers.forEach(clearTimeout);bubble.parentElement.remove()};
}

function autoGrow(){const box=$('question');box.style.height='auto';box.style.height=Math.min(box.scrollHeight,160)+'px';$('counter').textContent=box.value.length>1500?`· ${box.value.length}/2000`:''}
$('question').oninput=autoGrow;
$('question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('chatForm').requestSubmit()}};

$('chatForm').onsubmit=async e=>{
  e.preventDefault();
  const question=$('question').value.trim();
  if(busy||!question)return;
  if(question.length<3){toast('Please type at least 3 characters','error');return}
  busy=true;$('send').disabled=true;$('newChat').disabled=true;
  addMessage(question,'user');$('question').value='';autoGrow();
  const stopTyping=showTyping();
  try{
    const r=await api('/api/chat',{method:'POST',body:JSON.stringify({question,conversation_id:conversationId})});
    stopTyping();
    const bubble=addMessage(r.answer,'assistant',r.sources,true);
    if(r.status==='pending_approval'){
      const review=button('shield-check','Review approval request');review.onclick=()=>view('approval');
      bubble.append(review);drawIcons();refreshPending();
    }
  }catch(err){
    stopTyping();
    const bubble=addTurn('assistant');bubble.classList.add('error');
    const retry=button('rotate-ccw','Try again');
    retry.onclick=()=>{if(busy)return;bubble.parentElement.previousElementSibling.remove();bubble.parentElement.remove();$('question').value=question;$('chatForm').requestSubmit()};
    bubble.append(el('p','',err.message),retry);drawIcons();scrollDown();
  }finally{
    busy=false;$('send').disabled=false;$('newChat').disabled=false;$('question').focus();
  }
};

function resetChat(){$('messages').replaceChildren();$('hero').classList.remove('hidden')}
$('newChat').onclick=()=>{
  conversationId=newId();sessionStorage.setItem('atlas_conversation_id',conversationId);
  resetChat();view('chat');$('question').focus();
};
document.querySelectorAll('[data-q]').forEach(b=>b.onclick=()=>{$('question').value=b.dataset.q;autoGrow();$('chatForm').requestSubmit()});

// Restore the current conversation after a page refresh.
(async()=>{
  const id=conversationId;
  try{
    const r=await api(`/api/conversations/${id}/messages`);
    if(id===conversationId&&!$('messages').children.length)r.messages.forEach(m=>addMessage(m.content,m.role));
  }catch(e){console.warn('Could not restore the conversation:',e.message)}
})();

/* ---------- documents ---------- */
let uploading=false;
function setStep(step,text,percent){
  document.querySelectorAll('.steps li').forEach(li=>{
    const n=Number(li.dataset.step);
    li.className=n<step||step===4?'done':n===step?'active':'';
  });
  $('uploadText').textContent=text;
  $('uploadBar').style.width=percent+'%';
  $('uploadBar').parentElement.classList.toggle('busy',step===1||step===3);
}
function putFile(url,headers,file,onProgress){
  return new Promise((resolve,reject)=>{
    const xhr=new XMLHttpRequest();xhr.open('PUT',url);
    Object.entries(headers).forEach(([k,v])=>xhr.setRequestHeader(k,v));
    xhr.upload.onprogress=e=>{if(e.lengthComputable)onProgress(e.loaded/e.total)};
    xhr.onload=()=>xhr.status<300?resolve():reject(Error('S3 upload failed'));
    xhr.onerror=()=>reject(Error('Could not reach S3. Check the bucket CORS settings.'));
    xhr.send(file);
  });
}
async function uploadFile(file){
  if(uploading||!file)return;
  if(!/\.(pdf|docx|txt|md)$/i.test(file.name)){toast('Allowed types: PDF, DOCX, TXT, MD','error');return}
  if(file.size>10485760){toast('Maximum file size is 10 MB','error');return}
  uploading=true;$('dropzone').classList.add('busy');$('file').disabled=true;
  $('upload').classList.remove('hidden');$('uploadSpinner').classList.remove('hidden');$('uploadName').textContent=file.name;
  try{
    setStep(1,'Preparing a secure upload link…',8);
    const r=await api('/api/documents/uploads',{method:'POST',body:JSON.stringify({filename:file.name})});
    setStep(2,'Uploading…',15);
    await putFile(r.upload_url,r.headers,file,done=>setStep(2,`Uploading… ${Math.round(done*100)}%`,15+done*50));
    setStep(3,'Reading and indexing the document. This can take a minute…',80);
    await api('/api/documents/complete',{method:'POST',body:JSON.stringify({document_id:r.document_id})});
    setStep(4,'Ready. You can now ask questions about it.',100);
    toast('Document indexed');
  }catch(err){
    $('uploadText').textContent=`Upload failed: ${err.message}`;
    $('uploadBar').parentElement.classList.remove('busy');
    toast(err.message,'error');
  }finally{
    uploading=false;$('dropzone').classList.remove('busy');$('file').disabled=false;$('file').value='';
    $('uploadSpinner').classList.add('hidden');loadDocs();
  }
}
$('uploadForm').onsubmit=e=>e.preventDefault();
$('file').onchange=()=>uploadFile($('file').files[0]);
['dragenter','dragover','dragleave','drop'].forEach(type=>$('dropzone').addEventListener(type,e=>{
  e.preventDefault();
  $('dropzone').classList.toggle('over',type==='dragenter'||type==='dragover');
  if(type==='drop')uploadFile(e.dataTransfer.files[0]);
}));
// Stop a file dropped outside the box from replacing the page.
['dragover','drop'].forEach(type=>window.addEventListener(type,e=>e.preventDefault()));

const skeletons=()=>[el('div','skeleton'),el('div','skeleton'),el('div','skeleton')];
let documents=[];
function renderDocs(){
  const term=$('docSearch').value.trim().toLowerCase();
  const shown=documents.filter(d=>d.title.toLowerCase().includes(term));
  if(!shown.length){$('docs').replaceChildren(emptyState('inbox',documents.length?'No documents match your search.':'No documents yet. Upload one above.'));drawIcons();return}
  $('docs').replaceChildren(...shown.map(d=>{
    const row=el('div','card doc'),info=el('div','row'),tile=el('span','tile'),text=el('div');
    tile.append(icon('file-text'));
    text.append(el('strong','',d.title),el('small','',`Version ${d.current_version} · ${new Date(d.created_at).toLocaleString()}`));
    info.append(tile,text);
    row.append(info,el('span','badge '+d.status,d.status));
    return row;
  }));
  drawIcons();
}
async function loadDocs(){
  if(!$('docs').children.length)$('docs').replaceChildren(...skeletons());
  try{documents=(await api('/api/documents')).documents;renderDocs()}
  catch(e){$('docs').replaceChildren(emptyState('triangle-alert',e.message));drawIcons()}
}
$('refreshDocs').onclick=()=>{$('docs').replaceChildren();loadDocs()};
$('docSearch').oninput=renderDocs;
// Tell people on the chat screen when there is nothing to search yet.
async function checkDocs(){
  try{const r=await api('/api/documents');$('noDocs').classList.toggle('hidden',r.documents.some(d=>d.status==='ready'))}
  catch(e){console.warn(e.message)}
}
$('goUpload').onclick=()=>view('docs');

/* ---------- metrics ---------- */
function stats(id,rows,label){
  if(!rows.length){$(id).replaceChildren(el('span','muted','Nothing recorded yet.'));return}
  $(id).replaceChildren(...rows.map(row=>{
    const card=el('div','card');card.append(icon({metrics:'file-text',feedbackMetrics:'thumbs-up',guardrailMetrics:'shield-check'}[id]),el('strong','',row.total),el('span','',label(row)));return card;
  }));
}
async function loadMetrics(){
  ['metrics','feedbackMetrics','guardrailMetrics'].forEach(id=>$(id).replaceChildren(el('div','skeleton')));
  try{
    const [m,g]=await Promise.all([api('/api/admin/metrics'),api('/api/admin/guardrails')]);
    stats('metrics',m.documents,r=>`${r.status} documents`);
    stats('feedbackMetrics',m.feedback,r=>r.rating>0?'helpful':r.rating<0?'not helpful':'neutral');
    stats('guardrailMetrics',g.events,r=>r.action.replaceAll('_',' '));
    drawIcons();
  }catch(e){
    ['metrics','feedbackMetrics','guardrailMetrics'].forEach(id=>$(id).replaceChildren(el('span','muted',e.message)));
  }
}

/* ---------- admin approval workflow ---------- */
function showPending(count){$('pendingCount').textContent=count;$('pendingCount').classList.toggle('hidden',!count)}
async function refreshPending(){
  try{showPending((await api('/api/approvals')).approvals.filter(a=>a.status==='pending').length)}
  catch(e){console.warn(e.message)}
}
function ask(title,text){
  const box=$('confirmBox');$('confirmTitle').textContent=title;$('confirmText').textContent=text;box.returnValue='';box.showModal();
  return new Promise(resolve=>box.addEventListener('close',()=>resolve(box.returnValue==='yes'),{once:true}));
}
async function loadApprovals(){
  const root=$('approvalList');root.replaceChildren(...skeletons());
  try{
    const response=await api('/api/approvals');
    if(!Array.isArray(response.approvals))throw Error('Unexpected API response: approvals list missing');
    const approvals=response.approvals;
    const pending=approvals.filter(a=>a.status==='pending').length;
    showPending(pending);
    $('approvalSummary').textContent=`${pending} pending · ${approvals.length} total (most recent 100)`;
    root.replaceChildren();
    if(!approvals.length){root.append(emptyState('inbox','No approval requests yet. Try asking the chatbot to delete a document.'));drawIcons();return}
    for(const a of approvals){
      const card=el('article','card'),header=el('div','section-header');
      header.append(el('strong','',a.question),el('span','badge '+a.status,a.status));
      card.append(header,el('p','muted',`Requested by ${a.requester} · ${new Date(a.created_at).toLocaleString()}`));
      if(a.status==='pending'){
        const actions=el('div','actions');
        for(const [label,approve] of [['Approve',true],['Reject',false]]){
          const choice=button(approve?'check':'x',label,'btn '+(approve?'approve-button':'reject-button'));
          choice.onclick=async()=>{
            if(!await ask(`${label} this request?`,'This records a decision only and does not execute the requested action.'))return;
            actions.querySelectorAll('button').forEach(b=>b.disabled=true);
            try{
              const r=await api(`/api/approvals/${encodeURIComponent(a.id)}/decision`,{method:'POST',body:JSON.stringify({approve})});
              toast(`Request ${r.status}. No action executed.`);await loadApprovals();
            }catch(e){toast(e.message,'error');actions.querySelectorAll('button').forEach(b=>b.disabled=false)}
          };
          actions.append(choice);
        }
        card.append(actions);
      }else{
        card.append(el('p','muted',`Reviewed by ${a.reviewer||'unknown'} · ${a.reviewed_at?new Date(a.reviewed_at).toLocaleString():''} · No action executed`));
      }
      root.append(card);
    }
    drawIcons();
  }catch(e){
    root.replaceChildren(emptyState('triangle-alert',`Unable to load approvals: ${e.message}`));drawIcons();
    console.error('Approvals loading failed:',e);
  }
}
$('refreshApprovals').onclick=loadApprovals;

/* ---------- start ---------- */
const nearBottom=()=>$('chatScroll').scrollHeight-$('chatScroll').scrollTop-$('chatScroll').clientHeight<120;
$('chatScroll').onscroll=()=>$('toBottom').classList.toggle('hidden',nearBottom());
$('toBottom').onclick=scrollDown;
document.addEventListener('keydown',e=>{
  if(e.key==='/'&&!/INPUT|TEXTAREA/.test(document.activeElement.tagName)){e.preventDefault();view('chat');$('question').focus()}
});
drawIcons();checkDocs();refreshPending();
