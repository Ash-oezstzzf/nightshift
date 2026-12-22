import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** Outlines on a 24 by 24 grid, drawn for this app. */
const ICONS = {
  // Status
  ok: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 12.2l2.8 2.8L16 9.5',
  warn: 'M12 3.5 2.5 20h19zM12 10v4.5M12 17.2v.1',
  bad: 'M8.2 3h7.6L21 8.2v7.6L15.8 21H8.2L3 15.8V8.2zM9 9l6 6M15 9l-6 6',
  unknown:
    'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M9.6 9.6a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1.1.8-1.1 1.6M12 16.6v.1',
  progress: 'M12 3a9 9 0 1 0 9 9M12 7v5l3 2',
  // Evidence kinds
  service: 'M4 5h16v6H4zM4 13h16v6H4zM7.5 8v.1M7.5 16v.1',
  dep: 'M6 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6M18 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6M9 12h6',
  alert: 'M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 21h4',
  metric: 'M4 4v16h16M7 15l4-5 3 3 5-7',
  log: 'M6 3h9l4 4v14H6zM9 11h7M9 15h7',
  trace: 'M4 6h10M8 12h9M12 18h8',
  change: 'M12 3v18M5 8l7-5 7 5M7 21h10',
  runbook: 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM9 9h6M9 13h6',
  incident: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3.5 2',
  // Controls
  menu: 'M4 7h16M4 12h16M4 17h16',
  close: 'M6 6l12 12M18 6 6 18',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4',
  moon: 'M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5',
  key: 'M8 11a4 4 0 1 0 0 8 4 4 0 0 0 0-8M10.9 12.1 19.5 3.5M15.5 7.5l3 3M12.8 10.2l2 2',
  play: 'M7 4.5v15l12-7.5z',
  pause: 'M8 5v14M16 5v14',
  restart: 'M4 12a8 8 0 1 0 2.6-5.9M4 4v5h5',
  back: 'M19 12H5M11 6l-6 6 6 6',
  more: 'M6 9l6 6 6-6',
} as const;

export type IconName = keyof typeof ICONS;

/** Decorative: hidden from screen readers. Always put the words next to it. */
@Component({
  selector: 'app-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'icon' },
  template: `
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path [attr.d]="path()" />
    </svg>
  `,
})
export class Icon {
  readonly name = input.required<IconName>();
  protected readonly path = computed(() => ICONS[this.name()]);
}
