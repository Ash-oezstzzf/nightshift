import { DOCUMENT, DestroyRef, Injectable, computed, inject, signal } from '@angular/core';

export type Theme = 'dark' | 'light';

/** Also read by public/theme-init.js, which applies it before the first paint. */
const STORAGE_KEY = 'nightshift.theme';

/** The chosen theme, or the system's while nothing is chosen. */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly document = inject(DOCUMENT);
  private readonly systemLight = signal(false);
  private readonly chosen = signal<Theme | null>(this.read());

  readonly theme = computed<Theme>(() => this.chosen() ?? (this.systemLight() ? 'light' : 'dark'));

  constructor() {
    const query = this.document.defaultView?.matchMedia?.('(prefers-color-scheme: light)');
    if (!query) return;
    this.systemLight.set(query.matches);
    const onChange = (event: MediaQueryListEvent): void => this.systemLight.set(event.matches);
    query.addEventListener('change', onChange);
    inject(DestroyRef).onDestroy(() => query.removeEventListener('change', onChange));
  }

  toggle(): void {
    this.set(this.theme() === 'dark' ? 'light' : 'dark');
  }

  set(theme: Theme): void {
    this.chosen.set(theme);
    this.document.documentElement.setAttribute('data-theme', theme);
    try {
      this.document.defaultView?.localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // Storage is blocked: the choice lasts until the page closes.
    }
  }

  private read(): Theme | null {
    const attribute = this.document.documentElement.getAttribute('data-theme');
    return attribute === 'dark' || attribute === 'light' ? attribute : null;
  }
}
