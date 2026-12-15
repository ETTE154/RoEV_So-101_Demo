'use strict';

const stepButtons = [...document.querySelectorAll('#steps button[data-step]')];
const lessonPanes = [...document.querySelectorAll('[data-pane]')];
const lessonTitle = document.getElementById('lesson-title');
const lessonTask = document.getElementById('lesson-task');
const viewStart = document.getElementById('view-start');
const courseCount = document.getElementById('course-count');
const courseProgress = document.getElementById('course-progress');
const conditionText = document.getElementById('condition-text');
const conditionLabel = document.getElementById('condition-label');
const nextStep = document.getElementById('next-step');
const finishLesson = document.getElementById('finish-lesson');

function showStep(index, moveFocus = false) {
  const name = stepButtons[index].children[1].textContent;
  lessonTitle.textContent = `${index}. ${name}`;
  document.getElementById('bar-step').textContent = `${index}단계`;
  courseCount.textContent = `${index} / ${stepButtons.length}`;
  courseProgress.value = index;
  courseProgress.textContent = courseCount.textContent;
  const pane = lessonPanes[index];
  lessonTask.textContent = pane.dataset.task;
  viewStart.hidden = index === 0;
  conditionText.textContent = pane.dataset.condition;
  const lastStep = index === lessonPanes.length - 1;
  conditionLabel.textContent = lastStep ? '종료 조건' : '진행 조건';
  nextStep.hidden = lastStep;
  finishLesson.hidden = !lastStep;
  nextStep.disabled = !pane.hasAttribute('data-next-ready') || lastStep;
  if (!nextStep.disabled) nextStep.dataset.goto = String(index + 1);

  stepButtons.forEach((button, position) => {
    const current = position === index;
    const done = position < index;
    const ready = position === index + 1 && !nextStep.disabled;
    button.classList.toggle('done', done);
    button.classList.toggle('ready', ready);
    if (current) button.setAttribute('aria-current', 'step');
    else button.removeAttribute('aria-current');
    button.querySelector('small').textContent = current ? '현재' : done ? '완료' : ready ? '다음' : '잠김';
  });
  lessonPanes.forEach((pane, position) => { pane.hidden = position !== index; });
  document.getElementById('follower-connected').hidden = index === 0;
  document.getElementById('follower-fault').hidden = index !== 0;
  const stepList = document.getElementById('steps');
  if (stepList.scrollWidth > stepList.clientWidth) {
    const selected = stepButtons[index].getBoundingClientRect();
    const list = stepList.getBoundingClientRect();
    stepList.scrollLeft += selected.left - list.left - (stepList.clientWidth - selected.width) / 2;
  }
  if (moveFocus) {
    lessonTitle.focus({ preventScroll: true });
    const bounds = lessonTitle.getBoundingClientRect();
    const barBottom = document.querySelector('.topbar').getBoundingClientRect().bottom;
    if (bounds.top < barBottom || bounds.bottom > window.innerHeight) lessonTitle.scrollIntoView({ block: 'start' });
  }
}

stepButtons.forEach(button => {
  button.addEventListener('click', () => showStep(Number(button.dataset.step), true));
});
document.querySelectorAll('button[data-goto]').forEach(button => {
  button.addEventListener('click', () => showStep(Number(button.dataset.goto), true));
});
showStep(4);
