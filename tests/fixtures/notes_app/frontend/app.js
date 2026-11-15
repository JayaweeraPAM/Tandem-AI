// Notes UI. Talks to the API on the same origin, exactly as contracts/openapi.json defines it.
(function () {
  var token = null;
  var $ = function (sel) { return document.querySelector(sel); };
  var t = function (id) { return $('[data-testid=' + id + ']'); };

  function say(text, isError) {
    var m = $('#message');
    m.textContent = text;
    m.className = 'message' + (isError ? ' error' : '');
  }

  function api(method, path, body) {
    var headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (token) headers['Authorization'] = 'Bearer ' + token;
    return fetch(path, { method: method, headers: headers, body: body === undefined ? undefined : JSON.stringify(body) })
      .then(function (res) {
        if (res.status === 204) return { ok: true, status: 204, data: null };
        return res.json().catch(function () { return null; }).then(function (data) {
          return { ok: res.ok, status: res.status, data: data };
        });
      });
  }

  function show(loggedIn) {
    $('#auth').hidden = loggedIn;
    $('#app').hidden = !loggedIn;
    $('#logout').hidden = !loggedIn;
  }

  function render(notes) {
    var list = $('#notes');
    list.innerHTML = '';
    $('#empty').hidden = notes.length > 0;
    notes.forEach(function (n) {
      var li = document.createElement('li');
      li.className = 'note card';
      li.setAttribute('data-testid', 'note-item');
      var h = document.createElement('h3');
      h.textContent = n.title;
      var p = document.createElement('p');
      p.textContent = n.body;
      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'ghost';
      del.textContent = 'Delete';
      del.setAttribute('data-testid', 'note-delete');
      del.addEventListener('click', function () {
        api('DELETE', '/notes/' + n.id).then(function (r) {
          if (r.ok) { say('Note deleted'); loadNotes(); } else { say((r.data && r.data.error) || 'Could not delete', true); }
        });
      });
      li.appendChild(h); li.appendChild(p); li.appendChild(del);
      list.appendChild(li);
    });
  }

  function loadNotes() {
    return api('GET', '/notes').then(function (r) {
      if (r.ok) render(r.data || []); else say((r.data && r.data.error) || 'Could not load notes', true);
    });
  }

  $('#signup-form').addEventListener('submit', function (e) {
    e.preventDefault();
    api('POST', '/signup', { email: t('signup-email').value, password: t('signup-password').value }).then(function (r) {
      if (r.ok) say('Account created. You can log in now.'); else say((r.data && r.data.error) || 'Sign up failed', true);
    });
  });

  $('#login-form').addEventListener('submit', function (e) {
    e.preventDefault();
    api('POST', '/login', { email: t('login-email').value, password: t('login-password').value }).then(function (r) {
      if (r.ok && r.data && r.data.token) {
        token = r.data.token;
        show(true);
        say('Logged in');
        loadNotes();
      } else {
        say((r.data && r.data.error) || 'Log in failed', true);
      }
    });
  });

  $('#note-form').addEventListener('submit', function (e) {
    e.preventDefault();
    api('POST', '/notes', { title: t('note-title').value, body: t('note-body').value }).then(function (r) {
      if (r.ok) { t('note-title').value = ''; t('note-body').value = ''; say('Note added'); loadNotes(); }
      else say((r.data && r.data.error) || 'Could not add the note', true);
    });
  });

  $('#logout').addEventListener('click', function () {
    token = null;
    show(false);
    say('Logged out');
  });

  show(false);
})();
