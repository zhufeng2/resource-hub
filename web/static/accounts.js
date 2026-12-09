'use strict';
const usersList={page:1,pages:1,query:'',pageSize:20,request:0,owner:null};
async function loadUsers(){
  if(!state.user?.can_manage_users)return;
  const owner=state.csrf;
  if(usersList.owner!==owner){Object.assign(usersList,{page:1,pages:1,query:'',pageSize:20,owner});$('users-query').value='';$('users-page-size').value='20';}
  const request=++usersList.request;
  $('users-prev').disabled=$('users-next').disabled=true;
  $('users-table').replaceChildren();
  $('users-summary').textContent='加载中…';
  try{
    const params=new URLSearchParams({q:usersList.query,page:usersList.page,page_size:usersList.pageSize});
    const data=await api('/api/users?'+params);
    if(state.csrf!==owner||request!==usersList.request||!state.user?.can_manage_users)return;
    usersList.page=data.page;usersList.pages=data.pages;
    $('users-table').replaceChildren(...data.items.filter(user=>!user.is_admin).map(user=>node('tr',{},[node('td',{text:user.username}),node('td',{text:user.email||'未绑定'}),node('td',{text:user.is_admin?'管理员':'成员'}),node('td',{text:user.is_admin?'不限':user.daily_limit+' 次'}),node('td',{},[node('span',{class:'pill',text:user.enabled?'正常':'已停用'})]),node('td',{class:'user-actions'},[node('div',{class:'user-action-buttons'},[node('button',{class:'text-button',text:'编辑',onclick:()=>userEditor(user)}),node('button',{class:'text-button',text:'重置密码',onclick:()=>resetUserPassword(user)}),...(String(user.id)!==String(state.user.id)&&user.username!=='admin'?[userDeleteButton(user)]:[])])])])));
    if(!data.items.length)$('users-table').append(node('tr',{},[node('td',{colspan:'6',class:'users-empty',text:usersList.query?'没有找到匹配的账号':'暂无用户'})]));
    $('users-summary').textContent='共 '+data.total+' 个用户';
    $('users-page').textContent=data.page+' / '+data.pages;
    $('users-prev').disabled=data.page<=1;
    $('users-next').disabled=data.page>=data.pages;
  }catch(error){if(state.csrf===owner&&request===usersList.request){$('users-summary').textContent='加载失败，请重新搜索';toast(message(error));}}
}
$('users-search-form').addEventListener('submit',event=>{event.preventDefault();usersList.query=$('users-query').value.trim();usersList.page=1;loadUsers();});
$('users-query').addEventListener('input',()=>{if(!$('users-query').value&&usersList.query){usersList.query='';usersList.page=1;loadUsers();}});
$('users-page-size').addEventListener('change',()=>{usersList.pageSize=Number($('users-page-size').value);usersList.page=1;loadUsers();});
$('users-prev').addEventListener('click',()=>{if(usersList.page>1){usersList.page--;loadUsers();}});
$('users-next').addEventListener('click',()=>{if(usersList.page<usersList.pages){usersList.page++;loadUsers();}});
function userEditor(user=null){
  if(user?.is_admin)return;
  const form=node('form');
  const limit=node('input',{name:'daily_limit',type:'number',min:'0',max:'10000',value:user?.daily_limit??5,required:''});
  if(user){
    const enabled=node('input',{name:'enabled',type:'checkbox',checked:!!user.enabled});
    form.append(node('p',{text:user.username}),field('每日搜索额度',limit),
      node('label',{class:'toggle-row'},[node('span',{text:'启用账号'}),enabled]));
    openUserForm(form,'编辑账号','保存修改','PATCH',()=>{
      const changes={username:user.username};
      if(Number(limit.value)!==user.daily_limit)changes.daily_limit=Number(limit.value);
      if(enabled.checked!==Boolean(user.enabled))changes.enabled=enabled.checked;
      return changes;
    });
    return;
  }
  const username=node('input',{name:'username',maxlength:'64',required:''});
  const password=node('input',{name:'password',type:'password',minlength:'6',maxlength:'256',autocomplete:'new-password',required:''});
  form.append(field('账号',username),field('密码',password),field('每日搜索额度',limit));
  openUserForm(form,'创建用户','创建用户','POST',()=>({
    username:username.value,password:password.value,daily_limit:Number(limit.value)
  }));
}
function resetUserPassword(user){
  const form=node('form');
  const password=node('input',{name:'password',type:'password',minlength:'6',maxlength:'256',autocomplete:'new-password',required:''});
  form.append(node('p',{text:user.username}),field('新密码',password));
  openUserForm(form,'重置密码','确认重置','PATCH',()=>({username:user.username,password:password.value}));
}
function openUserForm(form,title,label,method,collectChanges){
  const error=node('p',{class:'form-error',role:'alert'});
  const submit=node('button',{type:'submit',class:'primary',text:label});
  const owner=state.csrf;
  form.append(error,node('div',{class:'form-actions'},[node('button',{type:'button',class:'secondary',text:'取消',onclick:closeModal}),submit]));
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(submit.disabled||state.csrf!==owner)return;
    const changes=collectChanges();
    if(Object.keys(changes).length===1){error.textContent='没有需要保存的修改。';return;}
    error.textContent='';
    submit.disabled=true;
    try{
      const result=await api('/api/users',{method,body:JSON.stringify(changes)});
      if(state.csrf!==owner)return;
      if(form.isConnected&&$('modal').open)closeModal();
      await loadUsers();
      const updated=changes.password
        ? (result.enabled===false?'密码已重置。账号停用中，启用后才能登录。':'密码已重置，请使用新密码登录。')
        : '账号已更新';
      if(state.csrf===owner)toast(method==='PATCH'?updated:'账号已创建');
    }catch(err){error.textContent=message(err);}
    finally{submit.disabled=false;}
  });
  openModal(title,form);
}
function userDeleteButton(user){
  const button=trashButton('删除账号 '+user.username,'删除账号');
  button.addEventListener('click',()=>confirmDeleteUser(user));return button;
}
$('add-user').addEventListener('click',()=>userEditor());

function confirmDeleteUser(user){
  if(user.is_admin)return;
  const form=node('form'),confirm=node('input',{required:'',autocomplete:'off',maxlength:'64',placeholder:'输入账号名确认', 'aria-label':'输入账号名确认'}),submit=node('button',{type:'submit',class:'primary',text:'删除账号',disabled:true}),owner=state.csrf;
  form.append(node('p',{text:'删除账号“'+user.username+'”及其登录、授权、绑定和搜索记录？此操作无法恢复。'}),confirm,node('div',{class:'form-actions'},[node('button',{type:'button',class:'secondary',text:'取消',onclick:closeModal}),submit]));
  confirm.addEventListener('input',()=>submit.disabled=confirm.value!==user.username);
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(confirm.value!==user.username||state.csrf!==owner)return;submit.disabled=true;
    try{
      await api('/api/users/'+encodeURIComponent(user.id),{method:'DELETE',body:JSON.stringify({username:confirm.value})});
      if(state.csrf!==owner)return;closeModal();await loadUsers();toast('账号已删除');
    }catch(error){if(state.csrf===owner){toast(message(error));submit.disabled=confirm.value!==user.username;}}
  });
  openModal('删除账号',form);
}
