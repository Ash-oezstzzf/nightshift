import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { AuthService } from '../../core/auth.service';
import { TIERS } from '../../shared/labels';

/** The page's own shape while it loads: as many tiles as the shop has services, then the panels. */
@Component({
  selector: 'app-dashboard-skeleton',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p class="visually-hidden" role="status">Loading the shop</p>
    <div class="shop" aria-hidden="true">
      <div class="shop__map map">
        @for (tier of tiers; track tier.name) {
          <div class="tier">
            <span class="tier__name">{{ tier.name }}</span>
            <div class="tier__tiles">
              @for (tile of tier.tiles; track tile) {
                <span class="skeleton__block tile-placeholder"></span>
              }
            </div>
          </div>
        }
      </div>
      <div class="shop__side">
        @for (panel of panels(); track panel) {
          <span class="skeleton__block" [class]="'panel-placeholder--' + panel"></span>
        }
      </div>
    </div>
  `,
})
export class DashboardSkeleton {
  private readonly auth = inject(AuthService);
  protected readonly tiers = TIERS.map((name) => ({
    name,
    tiles: Array.from({ length: name === 'Services' ? 6 : 2 }, (_, i) => i),
  }));
  protected readonly panels = computed(() =>
    this.auth.can('operator')
      ? ['alerts', 'report', 'incidents', 'controls']
      : ['alerts', 'report', 'incidents'],
  );
}
