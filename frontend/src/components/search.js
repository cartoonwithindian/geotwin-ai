import { escapeHtml } from '../lib/format.js';

const EXAMPLES = [
  'Example University, Delhi',
  'IIT Delhi Campus',
  'Jawaharlal Nehru University',
];

export class SearchController {
  constructor({ form, input, submit, hint, onSubmit }) {
    this.form = form;
    this.input = input;
    this.submit = submit;
    this.hint = hint;
    this.onSubmit = onSubmit;
    this.busy = false;
    this.exampleIndex = 0;
    this._bind();
    this._rotateHint();
  }

  _bind() {
    this._onSubmit = (event) => {
      event.preventDefault();
      if (this.busy) return;
      const value = this.input.value.trim().replace(/\s+/g, ' ');
      if (value.length < 2) {
        this.input.setCustomValidity('Enter a location name with at least 2 characters.');
        this.input.reportValidity();
        return;
      }
      this.input.setCustomValidity('');
      this.onSubmit?.(value);
      this.input.blur();
    };
    this._onInput = () => {
      this.input.setCustomValidity('');
      if (this.hint) this.hint.classList.toggle('is-hidden', Boolean(this.input.value));
    };
    this._onFocus = () => {
      if (this.hint) this.hint.classList.add('is-hidden');
    };
    this._onBlur = () => {
      if (this.hint) this.hint.classList.toggle('is-hidden', Boolean(this.input.value));
    };
    this._onKeydown = (event) => {
      if (event.key === 'Escape') {
        this.input.blur();
      }
    };
    this.form.addEventListener('submit', this._onSubmit);
    this.input.addEventListener('input', this._onInput);
    this.input.addEventListener('focus', this._onFocus);
    this.input.addEventListener('blur', this._onBlur);
    this.input.addEventListener('keydown', this._onKeydown);
  }

  _rotateHint() {
    if (!this.hint) return;
    this._hintTimer = setInterval(() => {
      if (this.input.value || document.activeElement === this.input) return;
      this.exampleIndex = (this.exampleIndex + 1) % EXAMPLES.length;
      this.hint.textContent = `e.g. ${EXAMPLES[this.exampleIndex]}`;
    }, 7000);
  }

  setBusy(busy) {
    this.busy = Boolean(busy);
    this.form.classList.toggle('is-busy', this.busy);
    this.input.disabled = this.busy;
    this.submit.disabled = this.busy;
    this.submit.setAttribute('aria-busy', String(this.busy));
    const label = this.submit.querySelector('.search-submit-label');
    if (label) label.textContent = this.busy ? 'Building' : 'Build twin';
  }

  setValue(value, { focus = false } = {}) {
    this.input.value = value ?? '';
    if (focus) this.input.focus();
  }

  focus() {
    this.input.focus();
    this.input.select();
  }

  setStatusText(text) {
    if (this.hint) this.hint.textContent = text;
  }

  renderExampleChips(container, onPick) {
    if (!container) return;
    container.innerHTML = EXAMPLES.map(
      (example) =>
        `<button type="button" data-example="${escapeHtml(example)}">${escapeHtml(example)}</button>`,
    ).join('');
    container.addEventListener('click', (event) => {
      const button = event.target.closest('[data-example]');
      if (!button) return;
      this.setValue(button.dataset.example, { focus: true });
      onPick?.(button.dataset.example);
    });
  }

  destroy() {
    clearInterval(this._hintTimer);
    this.form.removeEventListener('submit', this._onSubmit);
    this.input.removeEventListener('input', this._onInput);
    this.input.removeEventListener('focus', this._onFocus);
    this.input.removeEventListener('blur', this._onBlur);
    this.input.removeEventListener('keydown', this._onKeydown);
  }
}
