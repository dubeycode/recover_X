const menu = document.querySelector('.menu');
const search = document.querySelector('input[type=search]');
const links = [...document.querySelectorAll('#topics a')];
const chapters = links.map(link => document.querySelector(link.hash));
const pager = document.querySelector('.pager');

menu.onclick = () => menu.setAttribute('aria-expanded', menu.getAttribute('aria-expanded') !== 'true');

function filterTopics() {
  const words = search.value.toLowerCase().trim().split(/\s+/);
  links.forEach((link, i) => {
    const text = (link.textContent + ' ' + chapters[i].textContent).toLowerCase();
    link.hidden = !words.every(word => text.includes(word));
  });
  for (const group of document.querySelectorAll('.group')) {
    group.hidden = !group.querySelector('a:not([hidden])');
  }
  document.querySelector('#topics p').hidden = links.some(link => !link.hidden);
}
search.oninput = filterTopics;
search.onkeydown = event => {
  if (event.key !== 'Enter') return;
  event.preventDefault();
  const phrase = search.value.toLowerCase().trim();
  const match = links.find(link => link.textContent.toLowerCase().includes(phrase));
  (match || links.find(link => !link.hidden))?.click();
};

function showChapter() {
  const current = Math.max(0, links.findIndex(link => link.hash === location.hash));
  search.value = '';
  filterTopics();
  menu.setAttribute('aria-expanded', 'false');
  menu.textContent = 'Guide topics · ' + links[current].textContent;
  links.forEach((link, i) => {
    chapters[i].hidden = current !== i;
    if (i === current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  document.title = links[current].textContent + ' | RecoverX guide';
  pager.replaceChildren();
  for (const i of [current - 1, current + 1]) {
    if (!links[i]) continue;
    const link = document.createElement('a');
    link.href = links[i].hash;
    link.textContent = i < current ? '← ' + links[i].textContent : links[i].textContent + ' →';
    pager.append(link);
  }
  window.scrollTo({top:0,behavior:'instant'});
}
window.addEventListener('hashchange', showChapter);
document.addEventListener('click', event => {
  const link = event.target.closest('a[href^="#"]');
  if (link && link.hash === location.hash) {
    event.preventDefault();
    showChapter();
  }
});
showChapter();

const tabs = document.querySelectorAll('.tabs button');
const slides = document.querySelectorAll('#overview figure');
tabs.forEach((tab, index) => {
  tab.onclick = () => tabs.forEach((item, i) => {
    item.setAttribute('aria-pressed', i === index);
    slides[i].hidden = i !== index;
  });
});
tabs[0].click();

const dialog = document.querySelector('dialog');
const large = dialog.querySelector('img');
document.querySelectorAll('figure a').forEach(link => {
  link.onclick = event => {
    event.preventDefault();
    large.src = link.href;
    large.alt = link.querySelector('img').alt;
    large.classList.remove('zoom');
    dialog.showModal();
    large.parentElement.scrollTo(0, 0);
  };
});
large.onclick = event => {
  const x = event.offsetX / large.width;
  const y = event.offsetY / large.height;
  large.classList.toggle('zoom');
  const box = large.parentElement;
  box.scrollTo(x * large.width - box.clientWidth / 2, y * large.height - box.clientHeight / 2);
};
dialog.onclick = event => {
  if (event.target === dialog || event.target.closest('button')) dialog.close();
};

