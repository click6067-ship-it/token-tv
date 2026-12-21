'use strict';
// The clock receives a still image. Its dashboard preview can open the theme details.
{
 const panel = document.querySelector('#meter-about');
 const info = document.querySelector('#meter-info');
 const preview = document.querySelector('#meter-preview');
 info.onclick = preview.onclick = () => panel.showModal();
 panel.addEventListener('click', event => {
  if (event.target === panel) panel.close();
 });
}
