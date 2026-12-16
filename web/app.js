const state = {
  token: localStorage.getItem("hearth.token") || "",
  user: null,
  sort: "new",
  subreddit: "",
  threadId: null,
  replyTo: null,
};

async function api(method, path, body) {
  const headers = { Accept: "application/json" };
  if (state.token) headers.Authorization = "Bearer " + state.token;
  const opts = { method, headers };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || ("HTTP " + res.status));
  }
  return data.data;
}

function $(id) { return document.getElementById(id); }

function showAuth(err) {
  $("auth").classList.remove("hidden");
  $("app").classList.add("hidden");
  $("auth-error").textContent = err || "";
}

function showApp() {
  $("auth").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("who").innerHTML = `<span>${state.user.username}</span>
    <span class="muted">karma ${state.user.karma}</span>
    <button class="ghost" id="logout">Log out</button>`;
  $("logout").onclick = logout;
}

async function afterLogin(payload) {
  state.token = payload.token;
  localStorage.setItem("hearth.token", state.token);
  await api("POST", "/api/v1/connect");
  state.user = await api("GET", "/api/v1/me");
  showApp();
  await refreshAll();
}

async function logout() {
  try { await api("POST", "/api/v1/disconnect"); } catch (e) {}
  state.token = "";
  state.user = null;
  localStorage.removeItem("hearth.token");
  $("who").innerHTML = "";
  showAuth();
}

function postCard(post) {
  const el = document.createElement("article");
  el.className = "post";
  el.innerHTML = `
    <div class="meta">r/${post.subreddit} · ${post.author.username} · <span class="score">${post.score}</span></div>
    <h3>${escapeHtml(post.title)}</h3>
    <p>${escapeHtml(post.body)}</p>
    <div class="votes">
      <button data-vote="1">Upvote</button>
      <button class="ghost" data-vote="-1">Downvote</button>
      <button class="ghost" data-open>Comments (${post.comment_count})</button>
    </div>`;
  el.querySelector("[data-vote='1']").onclick = () => vote("post", post.id, 1);
  el.querySelector("[data-vote='-1']").onclick = () => vote("post", post.id, -1);
  el.querySelector("[data-open]").onclick = () => openThread(post.id);
  return el;
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

async function vote(target, id, direction) {
  await api("POST", "/api/v1/vote", { target, target_id: id, direction });
  await refreshFeed();
  if (state.threadId) await openThread(state.threadId);
  state.user = await api("GET", "/api/v1/me");
  showApp();
}

async function refreshSubs() {
  const data = await api("GET", "/api/v1/subreddits");
  const list = $("subs");
  list.innerHTML = "";
  const home = document.createElement("li");
  home.innerHTML = `<button class="link">Home feed</button>`;
  home.querySelector("button").onclick = () => { state.subreddit = ""; refreshFeed(); };
  list.appendChild(home);
  for (const sub of data.subreddits) {
    const li = document.createElement("li");
    li.innerHTML = `<button class="link">r/${sub.name} <span class="muted">${sub.members}</span></button>
      <button class="ghost">${sub.joined ? "Leave" : "Join"}</button>`;
    li.querySelector(".link").onclick = () => { state.subreddit = sub.name; refreshFeed(); };
    li.querySelector(".ghost").onclick = async () => {
      if (sub.joined) await api("DELETE", `/api/v1/r/${sub.name}/subscribe`);
      else await api("POST", `/api/v1/r/${sub.name}/subscribe`);
      await refreshAll();
    };
    list.appendChild(li);
  }
}

async function refreshFeed() {
  $("feed-title").textContent = state.subreddit ? `r/${state.subreddit}` : "Home feed";
  const path = state.subreddit
    ? `/api/v1/r/${state.subreddit}/posts?sort=${state.sort}&limit=25`
    : `/api/v1/feed?sort=${state.sort}&limit=25`;
  const data = await api("GET", path);
  const box = $("posts");
  box.innerHTML = "";
  if (!data.posts.length) {
    box.innerHTML = `<p class="muted">No posts yet. Join a community and write one.</p>`;
    return;
  }
  for (const post of data.posts) box.appendChild(postCard(post));
}

async function refreshInbox() {
  const data = await api("GET", "/api/v1/messages?limit=20");
  const box = $("inbox");
  box.innerHTML = "";
  if (!data.messages.length) {
    box.innerHTML = `<p class="muted">No messages.</p>`;
    return;
  }
  for (const msg of data.messages) {
    const div = document.createElement("div");
    div.className = "msg";
    div.innerHTML = `<div class="meta">${escapeHtml(msg.from)} → ${escapeHtml(msg.to)}</div>
      <div>${escapeHtml(msg.body)}</div>
      <button class="ghost">Reply</button>`;
    div.querySelector("button").onclick = async () => {
      const body = prompt("Reply");
      if (!body) return;
      await api("POST", `/api/v1/messages/${msg.id}/reply`, { body });
      await refreshInbox();
    };
    box.appendChild(div);
  }
}

async function refreshAll() {
  await Promise.all([refreshSubs(), refreshFeed(), refreshInbox()]);
}

function renderComments(nodes, parent) {
  for (const node of nodes) {
    const div = document.createElement("div");
    div.className = "comment";
    div.innerHTML = `<div class="meta">${escapeHtml(node.author.username)} · ${node.score}</div>
      <div>${escapeHtml(node.body)}</div>
      <button class="ghost">Reply</button>`;
    div.querySelector("button").onclick = () => {
      state.replyTo = node.id;
      $("comment-body").placeholder = "Reply to comment #" + node.id;
      $("comment-body").focus();
    };
    parent.appendChild(div);
    renderComments(node.replies || [], div);
  }
}

async function openThread(postId) {
  state.threadId = postId;
  state.replyTo = null;
  const post = await api("GET", `/api/v1/posts/${postId}`);
  const tree = await api("GET", `/api/v1/posts/${postId}/comments?limit=80&max_depth=8`);
  $("thread-post").innerHTML = `<div class="meta">r/${post.subreddit} · ${post.author.username}</div>
    <h2>${escapeHtml(post.title)}</h2>
    <p>${escapeHtml(post.body)}</p>`;
  $("comments").innerHTML = "";
  renderComments(tree.comments, $("comments"));
  $("thread").classList.remove("hidden");
}

$("login-form").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const payload = await api("POST", "/api/v1/login", {
      username: $("username").value,
      password: $("password").value,
    });
    await afterLogin(payload);
  } catch (err) {
    showAuth(err.message);
  }
};

$("register-btn").onclick = async () => {
  try {
    const payload = await api("POST", "/api/v1/register", {
      username: $("username").value,
      password: $("password").value,
    });
    await afterLogin(payload);
  } catch (err) {
    showAuth(err.message);
  }
};

$("search-form").onsubmit = async (ev) => {
  ev.preventDefault();
  if (!state.token) return;
  const q = $("search").value.trim();
  if (!q) { refreshFeed(); return; }
  const data = await api("GET", "/api/v1/search?q=" + encodeURIComponent(q));
  const box = $("posts");
  box.innerHTML = "";
  $("feed-title").textContent = "Search: " + q;
  for (const post of data.posts) box.appendChild(postCard(post));
};

$("create-sub").onsubmit = async (ev) => {
  ev.preventDefault();
  const name = $("new-sub").value.trim();
  if (!name) return;
  await api("POST", "/api/v1/subreddits", { name, description: name });
  await api("POST", `/api/v1/r/${name}/subscribe`);
  $("new-sub").value = "";
  state.subreddit = name.toLowerCase();
  await refreshAll();
};

$("post-form").onsubmit = async (ev) => {
  ev.preventDefault();
  const sub = state.subreddit || (state.user.subscriptions[0] || "");
  if (!sub) { alert("Join or create a community first."); return; }
  await api("POST", `/api/v1/r/${sub}/posts`, {
    title: $("post-title").value,
    body: $("post-body").value,
  });
  $("post-title").value = "";
  $("post-body").value = "";
  await refreshFeed();
};

$("dm-form").onsubmit = async (ev) => {
  ev.preventDefault();
  await api("POST", "/api/v1/messages", { to: $("dm-to").value, body: $("dm-body").value });
  $("dm-body").value = "";
  await refreshInbox();
};

$("comment-form").onsubmit = async (ev) => {
  ev.preventDefault();
  const payload = { body: $("comment-body").value };
  if (state.replyTo) payload.parent_id = state.replyTo;
  await api("POST", `/api/v1/posts/${state.threadId}/comments`, payload);
  $("comment-body").value = "";
  state.replyTo = null;
  $("comment-body").placeholder = "Add a comment";
  await openThread(state.threadId);
  await refreshFeed();
};

$("close-thread").onclick = () => $("thread").classList.add("hidden");
document.querySelectorAll(".chip").forEach((chip) => {
  chip.onclick = () => {
    document.querySelectorAll(".chip").forEach((c) => c.classList.remove("on"));
    chip.classList.add("on");
    state.sort = chip.dataset.sort;
    refreshFeed();
  };
});

(async function boot() {
  if (!state.token) { showAuth(); return; }
  try {
    await api("POST", "/api/v1/connect");
    state.user = await api("GET", "/api/v1/me");
    showApp();
    await refreshAll();
  } catch (err) {
    logout();
  }
})();
