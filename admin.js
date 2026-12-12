(() => {
  const login = document.getElementById('login-form');
  const dashboard = document.getElementById('admin-dashboard');
  const actions = document.getElementById('admin-actions');
  const status = document.getElementById('admin-status');
  const uploadStatus = document.getElementById('upload-status');
  const cookieForm = document.getElementById('cookie-form');
  const preview = document.getElementById('photo-preview');
  const addButton = document.getElementById('add-cookie');
  let photo = null;
  let previewUrl = null;
  let uploading = false;

  function message(target, text, error = false) {
    target.textContent = text;
    target.dataset.error = String(error);
  }

  if (location.hostname.endsWith('.github.io')) {
    login.hidden = true;
    message(status,
      'Host admin requires the Bake Off server. GitHub Pages is static and cannot save cookies or ballots. '
      + 'Run server.py and open /admin on that server.',
      true);
    return;
  }

  function authenticated(value) {
    login.hidden = value;
    dashboard.hidden = !value;
    actions.hidden = !value;
    if (!value) document.getElementById('vote-counts').replaceChildren();
  }

  async function request(url, body) {
    const options = body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    };
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401) authenticated(false);
      throw new Error(data.error || 'Unable to complete request. Please try again.');
    }
    return data;
  }

  async function loadCounts() {
    const data = await request('/api/admin/cookies');
    const rows = document.getElementById('vote-counts');
    rows.replaceChildren();
    if (!data.cookies.length) {
      const row = rows.insertRow();
      const cell = row.insertCell();
      cell.colSpan = 3;
      cell.textContent = 'No cookies yet. Add the first photo above.';
    }
    data.cookies.forEach(cookie => {
      const row = rows.insertRow();
      [cookie.name, cookie.tasting, cookie.decorated].forEach(value => {
        row.insertCell().textContent = String(value);
      });
    });
  }

  login.addEventListener('submit', async event => {
    event.preventDefault();
    const button = login.querySelector('button');
    button.disabled = true;
    try {
      await request('/api/admin/login', {password: new FormData(login).get('password')});
      login.reset();
      authenticated(true);
      await loadCounts();
      message(status, 'You are logged in. Add cookies below or watch the vote counts.');
    } catch (error) {
      message(status, error.message, true);
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById('logout').addEventListener('click', async () => {
    try {
      await request('/api/admin/logout', {});
      authenticated(false);
      cookieForm.reset();
      photo = null;
      preview.hidden = true;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = null;
      message(status, 'You are logged out.');
    } catch (error) {
      message(status, error.message, true);
    }
  });

  function selectPhoto(event) {
    if (uploading) return;
    photo = event.target.files[0] || null;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    preview.hidden = true;
    if (photo) {
      previewUrl = URL.createObjectURL(photo);
      preview.src = previewUrl;
      preview.hidden = false;
      const other = event.target.id === 'cookie-camera' ? 'cookie-upload' : 'cookie-camera';
      document.getElementById(other).value = '';
    }
    message(uploadStatus, '');
  }
  ['cookie-camera', 'cookie-upload'].forEach(id => {
    document.getElementById(id).addEventListener('change', selectPhoto);
  });

  async function encodePhoto(file) {
    if (file.size > 30 * 1024 * 1024) throw new Error('Choose a photo smaller than 30 MB.');
    let bitmap;
    try {
      bitmap = await createImageBitmap(file);
    } catch {
      throw new Error('Unable to read this photo. Use JPEG, PNG, or WebP; convert HEIC photos first.');
    }
    try {
      const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      const context = canvas.getContext('2d');
      if (!context) throw new Error('Your browser cannot prepare photos. Try another browser.');
      context.fillStyle = '#ffffff';
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', 0.85).split(',')[1];
    } finally {
      bitmap.close();
    }
  }

  cookieForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!photo) {
      message(uploadStatus, 'Take or choose a cookie photo first.', true);
      return;
    }
    const name = new FormData(cookieForm).get('name').trim();
    const selectedPhoto = photo;
    uploading = true;
    addButton.disabled = true;
    cookieForm.querySelectorAll('input').forEach(input => { input.disabled = true; });
    message(uploadStatus, 'Preparing and uploading your cookie...');
    try {
      const encoded = await encodePhoto(selectedPhoto);
      await request('/api/admin/cookies', {name, photo: encoded});
      cookieForm.reset();
      photo = null;
      preview.hidden = true;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = null;
      message(uploadStatus, `${name} is now in the public cookie lineup.`);
      try {
        await loadCounts();
      } catch (error) {
        message(status, `Cookie saved, but vote counts could not refresh: ${error.message}`, true);
      }
    } catch (error) {
      message(uploadStatus, error.message, true);
    } finally {
      uploading = false;
      addButton.disabled = false;
      cookieForm.querySelectorAll('input').forEach(input => { input.disabled = false; });
    }
  });

  document.getElementById('refresh-results').addEventListener('click', async () => {
    try {
      await loadCounts();
      message(status, 'Vote counts updated.');
    } catch (error) {
      message(status, error.message, true);
    }
  });
  setInterval(async () => {
    if (!dashboard.hidden && !document.hidden) {
      try {
        await loadCounts();
      } catch (error) {
        message(status, error.message, true);
      }
    }
  }, 15000);
  (async () => {
    try {
      const response = await fetch('/api/admin/session');
      if (response.status === 401) return;
      if (!response.ok) throw new Error('Unable to check your admin session. Please try again.');
      authenticated(true);
      await loadCounts();
      message(status, 'Your admin session is active.');
    } catch (error) {
      message(status, error.message, true);
    }
  })();
})();
