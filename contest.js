(() => {
  const gallery = document.getElementById('contest-gallery');
  const form = document.getElementById('vote-form');
  const status = document.getElementById('vote-status');
  const submit = document.getElementById('vote-submit');
  let signature = '';
  let submitting = false;
  let loadFailed = false;

  function message(text, error = false) {
    status.textContent = text;
    status.dataset.error = String(error);
  }

  async function loadCookies() {
    try {
      const response = await fetch('/api/cookies');
      if (!response.ok) throw new Error('Unable to load contest cookies. Please try again.');
      const data = await response.json();
      const nextSignature = JSON.stringify(data.cookies);
      if (nextSignature === signature) {
        if (loadFailed) message(data.cookies.length ? 'Cookie lineup is up to date.' : 'The cookie lineup is coming!');
        loadFailed = false;
        return;
      }
      const selected = new FormData(form);
      gallery.replaceChildren();
      data.cookies.forEach(cookie => {
        const card = document.createElement('article');
        card.className = 'cookie-card';
        const figure = document.createElement('figure');
        figure.className = 'cookie-photo';
        const image = document.createElement('img');
        image.src = cookie.photo;
        image.alt = cookie.name;
        image.loading = 'lazy';
        figure.append(image);
        const title = document.createElement('h3');
        title.textContent = cookie.name;
        card.append(figure, title);
        [['tasting', 'Best Tasting'], ['decorated', 'Best Decorated']].forEach(([category, label]) => {
          const choice = document.createElement('label');
          choice.className = 'cookie-choice';
          const input = document.createElement('input');
          input.type = 'radio';
          input.name = category;
          input.value = String(cookie.id);
          input.required = true;
          input.checked = selected.get(category) === input.value;
          input.setAttribute('aria-label', `${label}: ${cookie.name}`);
          choice.append(input, document.createTextNode(label));
          card.append(choice);
        });
        gallery.append(card);
      });
      signature = nextSignature;
      loadFailed = false;
      submit.disabled = submitting || data.cookies.length === 0;
      if (!data.cookies.length) {
        message('The cookie lineup is coming! Once the host adds photos, you can vote here.');
      } else if (!submitting) {
        message('Pick one cookie in each category, then submit your ballot. Tap a choice again to unselect it.');
      }
    } catch (error) {
      loadFailed = true;
      message(error.message, true);
    }
  }

  // Radios can't normally be unchecked, so tapping a selected choice again clears it.
  gallery.addEventListener('pointerdown', event => {
    const input = event.target.closest('.cookie-choice')?.querySelector('input');
    if (input) input.dataset.wasChecked = String(input.checked);
  });
  gallery.addEventListener('click', event => {
    const input = event.target;
    if (!input.matches('.cookie-choice input')) return;
    if (input.dataset.wasChecked === 'true') input.checked = false;
    delete input.dataset.wasChecked;
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const fields = new FormData(form);
    submitting = true;
    submit.disabled = true;
    message('Saving your votes...');
    try {
      const response = await fetch('/api/votes', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          name: fields.get('name'),
          tasting: Number(fields.get('tasting')),
          decorated: Number(fields.get('decorated'))
        })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Unable to save votes. Please try again.');
      form.reset();
      message(data.message);
    } catch (error) {
      message(error.message, true);
    } finally {
      submitting = false;
      submit.disabled = gallery.children.length === 0;
    }
  });
  document.getElementById('refresh-cookies').addEventListener('click', loadCookies);
  document.getElementById('tab-vote').addEventListener('click', loadCookies);
  setInterval(() => {
    if (!document.hidden && !document.getElementById('panel-vote').hidden && !submitting) {
      loadCookies();
    }
  }, 15000);
  loadCookies();
})();
