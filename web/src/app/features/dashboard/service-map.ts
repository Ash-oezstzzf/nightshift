import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import type { SimState } from '../../core/api-types';
import { TIERS, tierOf } from '../../shared/labels';
import { ServiceDialog } from './service-dialog';
import { ServiceTile } from './service-tile';

/** The services, grouped by where they sit in the shop: edge, services, async work, data. */
@Component({
  selector: 'app-service-map',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ServiceDialog, ServiceTile],
  template: `
    <div class="map">
      @for (tier of tiers(); track tier.name) {
        <section class="tier" [attr.aria-labelledby]="'tier-' + tier.name">
          <h2 class="tier__name" [id]="'tier-' + tier.name">{{ tier.name }}</h2>
          <ul class="plain-list tier__tiles">
            @for (service of tier.services; track service.name) {
              <li>
                <app-service-tile
                  [service]="service"
                  [alerts]="shop().alerts"
                  [tick]="shop().tick"
                  (opened)="open.set($event)"
                />
              </li>
            }
          </ul>
        </section>
      }
    </div>
    <app-service-dialog [name]="open()" [shop]="shop()" (closed)="open.set(null)" />
  `,
})
export class ServiceMap {
  readonly shop = input.required<SimState>();
  protected readonly open = signal<string | null>(null);
  protected readonly tiers = computed(() =>
    TIERS.map((name) => ({
      name,
      services: this.shop().services.filter((service) => tierOf(service.kind) === name),
    })).filter((tier) => tier.services.length > 0),
  );
}
