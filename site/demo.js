const samples = [
  [
    ['IMG_0428.JPG', '3.2 MB', 'Quick Scan', 'Validated', 'The JPEG structure passed validation. Preview the photo to check for missing details.'],
    ['Sunset.MP4', '42 MB', 'Deep Scan', 'Incomplete', 'The end of the video is missing. A player may only be able to show part of this clip.'],
    ['Map.PNG', '820 KB', 'Quick Scan', 'Complete', 'All PNG chunks passed their checksum checks.']
  ],
  [
    ['Project.ZIP', '8.7 MB', 'Quick Scan', 'Complete', 'The archive opened and the checksums matched for every entry.'],
    ['Notes.PDF', '410 KB', 'Deep Scan', 'Incomplete', 'The scan found a PDF header but no end marker. Some pages may be missing.'],
    ['Interview.WAV', '18 MB', 'Deep Scan', 'Validated', 'The audio header matches the available data. Listen to the file to confirm the recording.']
  ],
  [
    ['IMG_0281.JPG', '2.4 MB', 'Android trash', 'Recently deleted', 'The photo is still available in shared storage. Save a copy before the phone empties its trash.'],
    ['Screenshot.PNG', '620 KB', 'Android trash', 'Recently deleted', 'The original screenshot is still in the phone’s trash. Saving a copy leaves it there.'],
    ['Preview.JPG', '36 KB', 'Thumbnail cache', 'Preview only', 'This small cached image may help identify the photo. The full-size original was not found.']
  ]
];

const sources = document.querySelectorAll('.sources button');
const files = document.querySelector('#files');
const info = document.querySelector('#info');

function showSource(index) {
  sources.forEach((button, i) => button.setAttribute('aria-pressed', i === index));
  files.replaceChildren();
  for (const [name, size, method, status, explanation] of samples[index]) {
    const row = document.createElement('button');
    row.innerHTML = '<b>' + name.split('.').pop() + '</b>' + name + '<span>' + size + '</span>';
    row.onclick = () => {
      for (const button of files.children) button.setAttribute('aria-pressed', button === row);
      info.innerHTML = '<strong>' + method + '</strong><h3>' + status + '</h3><p>' + explanation + '</p>';
    };
    files.append(row);
  }
  files.firstChild.click();
}

sources.forEach((button, i) => button.onclick = () => showSource(i));
showSource(0);

// Open linked chapters on first load, repeated clicks, and history navigation.
function revealTopic(hash) {
  const target = document.getElementById(hash.slice(1));
  if (!target) return;
  const topic = target.closest('details');
  if (!topic) return;
  for (let section = topic; section; section = section.parentElement.closest('details')) {
    section.open = true;
  }
  target.scrollIntoView();
}

window.addEventListener('hashchange', () => revealTopic(location.hash));
document.addEventListener('click', event => {
  const link = event.target.closest('a[href^="#"]');
  if (link && link.hash === location.hash) revealTopic(link.hash);
});
revealTopic(location.hash);

// Preserve bookmarks from the original single-page guide.
if (/^#guide(?:-[a-z]+)?$/.test(location.hash)) {
  location.replace('guide.html' + (location.hash === '#guide' ? '' : location.hash));
}
