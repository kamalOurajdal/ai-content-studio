import { Component, Injectable, OnDestroy, computed, inject, signal } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { NavigationEnd, Router, RouterLink, provideRouter } from '@angular/router';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { DatePipe, JsonPipe, TitleCasePipe, NgTemplateOutlet } from '@angular/common';
import { A11yModule } from '@angular/cdk/a11y';
import { Create, ProjectDetail, ProjectOut, Scene } from './contracts';

type Channel = {
  id: string;
  name: string;
  niche: string;
  language: string;
  timezone: string;
  config?: Record<string, unknown>;
};
type Topic = {
  id: string;
  title: string;
  source: string;
  url: string;
  score: number;
  country: string;
};
type Publication = {
  id: string;
  project_id: string;
  platform: string;
  status: string;
  scheduled_at: string;
};
type Provider = {
  id: string;
  name: string;
  mode: string;
  enabled: boolean;
  capabilities: string[];
};
type Budget = {
  estimated_usd: number;
  actual_usd: number;
  reserved_usd: number;
  daily_limit_usd: number;
  monthly_limit_usd: number;
  currency: string;
};
type Analytics = {
  published_count: number;
  snapshots: unknown[];
  recommendations: string[];
  availability: string;
};
const navigation = [
  ['overview', 'Overview'],
  ['studio', 'Content Studio'],
  ['trends', 'Trend Discovery'],
  ['projects', 'Video Projects'],
  ['approvals', 'Approval Queue'],
  ['calendar', 'Publishing Calendar'],
  ['channels', 'Channels'],
  ['analytics', 'Analytics'],
  ['providers', 'Providers'],
  ['costs', 'Cost Management'],
  ['settings', 'Settings'],
] as const;
@Injectable({ providedIn: 'root' })
class Api {
  token = signal(sessionStorage.getItem('studio-token') || '');
  async request<T>(path: string, method = 'GET', body?: unknown, key?: string): Promise<T> {
    const headers: Record<string, string> = { Authorization: 'Bearer ' + this.token() };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (key) headers['Idempotency-Key'] = key;
    const res = await fetch('/api/v1/' + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) {
      const error = await res.json().catch(() => ({ detail: res.statusText }));
      throw Error(
        typeof error.detail === 'string'
          ? error.detail
          : 'Check the submitted fields (' + res.status + ')',
      );
    }
    return res.json() as Promise<T>;
  }
  projects = () => this.request<ProjectOut[]>('projects?limit=100');
  project = (id: string) => this.request<ProjectDetail>('projects/' + id);
  create = (body: Create, key: string) => this.request<ProjectOut>('projects', 'POST', body, key);
}
@Component({
  selector: 'studio-root',
  standalone: true,
  imports: [
    ReactiveFormsModule,
    RouterLink,
    DatePipe,
    JsonPipe,
    TitleCasePipe,
    NgTemplateOutlet,
    A11yModule,
  ],
  templateUrl: './studio.html',
})
class Studio implements OnDestroy {
  api = inject(Api);
  router = inject(Router);
  nav = navigation;
  page = signal('overview');
  selected = signal<ProjectDetail | null>(null);
  me = signal<{ role: string; workspace_id: string } | null>(null);
  projects = signal<ProjectOut[]>([]);
  channels = signal<Channel[]>([]);
  topics = signal<Topic[]>([]);
  posts = signal<Publication[]>([]);
  providers = signal<Provider[]>([]);
  budget = signal<Budget | null>(null);
  analytics = signal<Analytics | null>(null);
  settings = signal<Record<string, unknown>>({});
  busy = signal(false);
  error = signal('');
  notice = signal('');
  editing = signal(false);
  mobile = signal(false);
  filter = signal('');
  sourceTopic = signal<string | undefined>(undefined);
  review = computed(() => this.projects().filter((p) => p.status === 'AWAITING_APPROVAL'));
  listed = computed(() =>
    (this.page() === 'approvals' ? this.review() : this.projects()).filter((p) =>
      p.title.toLowerCase().includes(this.filter().toLowerCase()),
    ),
  );
  title = computed(
    () => this.selected()?.title || this.nav.find((v) => v[0] === this.page())?.[1] || 'Overview',
  );
  token = new FormControl('', { nonNullable: true, validators: Validators.required });
  studio = new FormGroup({
    idea: new FormControl('', {
      nonNullable: true,
      validators: [Validators.required, Validators.minLength(4), Validators.maxLength(1200)],
    }),
    channel_id: new FormControl('observatory', { nonNullable: true }),
    profile: new FormControl('balanced', { nonNullable: true }),
    content_type: new FormControl('fiction', { nonNullable: true }),
    duration_seconds: new FormControl(75, {
      nonNullable: true,
      validators: [Validators.min(65), Validators.max(90)],
    }),
    budget_usd: new FormControl(1, { nonNullable: true, validators: Validators.min(0) }),
  });
  time = new FormControl('', { nonNullable: true });
  platform = new FormControl('youtube', { nonNullable: true });
  reason = new FormControl('', { nonNullable: true });
  channelName = new FormControl('', { nonNullable: true });
  niche = new FormControl('', { nonNullable: true });
  zone = new FormControl('America/New_York', { nonNullable: true });
  dark = signal(localStorage.getItem('studio-theme') !== 'light');
  sceneDrafts: Scene[] = [];
  private timer?: ReturnType<typeof setInterval>;
  private stream?: AbortController;
  private streamProject = '';
  calendarMonth = signal(new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  displayZone = signal(Intl.DateTimeFormat().resolvedOptions().timeZone);
  calendarDays = computed(() => {
    const month = this.calendarMonth(),
      year = month.getFullYear(),
      m = month.getMonth();
    const count = new Date(year, m + 1, 0).getDate(),
      offset = new Date(year, m, 1).getDay();
    const fmt = new Intl.DateTimeFormat('en-CA', {
      timeZone: this.displayZone(),
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    });
    const posts = this.posts();
    return Array.from({ length: Math.ceil((count + offset) / 7) * 7 }, (_, i) => {
      const day = i - offset + 1,
        active = day >= 1 && day <= count;
      const key = [year, String(m + 1).padStart(2, '0'), String(day).padStart(2, '0')].join('-');
      return {
        day: active ? day : null,
        posts: active ? posts.filter((p) => fmt.format(new Date(p.scheduled_at)) === key) : [],
      };
    });
  });
  shiftMonth(n: number) {
    const at = this.calendarMonth();
    this.calendarMonth.set(new Date(at.getFullYear(), at.getMonth() + n, 1));
  }
  stopStream() {
    this.stream?.abort();
    this.stream = undefined;
    this.streamProject = '';
  }
  async watch(id: string) {
    if (this.streamProject === id) return;
    this.stopStream();
    const controller = new AbortController();
    this.stream = controller;
    this.streamProject = id;
    try {
      const res = await fetch('/api/v1/projects/' + encodeURIComponent(id) + '/events', {
        headers: { Authorization: 'Bearer ' + this.api.token() },
        signal: controller.signal,
      });
      if (!res.ok || !res.body) return;
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending = '';
      while (!controller.signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += value;
        const part = pending.lastIndexOf('\n\n');
        if (part < 0) continue;
        const completed = pending.slice(0, part);
        pending = pending.slice(part + 2);
        if (completed.includes('data:') && !this.editing()) await this.loadDetail();
      }
    } catch {
      /* Periodic refresh continues when an event stream disconnects. */
    } finally {
      if (this.stream === controller) {
        this.streamProject = '';
        this.stream = undefined;
      }
    }
  }
  private serial = 0;
  private submitKey = '';
  private submitHash = '';
  constructor() {
    document.documentElement.dataset['theme'] = this.dark() ? 'dark' : 'light';
    this.router.events.subscribe((e) => {
      if (e instanceof NavigationEnd) {
        this.syncPath();
        if (this.me()) void this.loadDetail();
      }
    });
    if (this.api.token()) void this.login(true);
  }
  syncPath() {
    this.stopStream();
    const [p] = this.router.url.split('?')[0].split('/').filter(Boolean);
    this.page.set(this.nav.some((v) => v[0] === p) ? p : 'overview');
    this.selected.set(null);
    this.editing.set(false);
    this.mobile.set(false);
    this.filter.set('');
    this.error.set('');
  }
  async loadDetail() {
    const [, p, id] = this.router.url.split('?')[0].split('/');
    if (p === 'projects' && id) {
      const ticket = ++this.serial;
      try {
        const item = await this.api.project(encodeURIComponent(id));
        const previous = this.selected();
        const priorUrl = previous?.assets['preview.mp4'];
        if (
          previous?.id === item.id &&
          previous.version === item.version &&
          priorUrl &&
          Number(new URL(priorUrl, location.origin).searchParams.get('expires')) >
            Date.now() / 1000 + 90
        ) {
          item.assets = previous.assets;
        }
        if (ticket === this.serial && this.router.url.split('?')[0] === '/projects/' + id) {
          this.selected.set(item);
          if (
            ![
              'APPROVED',
              'AWAITING_APPROVAL',
              'FAILED',
              'CANCELLED',
              'PUBLISHED',
              'REJECTED',
            ].includes(item.status)
          )
            void this.watch(id);
          else this.stopStream();
        }
      } catch (e) {
        this.fail(e);
      }
    }
  }
  fail(e: unknown) {
    this.error.set(e instanceof Error ? e.message : String(e));
  }
  async login(existing = false) {
    this.busy.set(true);
    this.error.set('');
    if (!existing) this.api.token.set(this.token.value.trim());
    try {
      this.me.set(await this.api.request('me'));
      sessionStorage.setItem('studio-token', this.api.token());
      this.token.reset();
      await this.refresh();
      await this.loadDetail();
      if (!this.timer)
        this.timer = setInterval(() => {
          if (!document.hidden && !this.busy() && !this.editing()) void this.refresh(true);
        }, 7000);
    } catch (e) {
      this.me.set(null);
      sessionStorage.removeItem('studio-token');
      this.fail(e);
    } finally {
      this.busy.set(false);
    }
  }
  logout() {
    this.stopStream();
    clearInterval(this.timer);
    this.timer = undefined;
    this.me.set(null);
    this.api.token.set('');
    sessionStorage.removeItem('studio-token');
    this.selected.set(null);
    this.notice.set('');
  }
  ngOnDestroy() {
    this.stopStream();
    clearInterval(this.timer);
  }
  toggleTheme() {
    this.dark.update((v) => !v);
    const value = this.dark() ? 'dark' : 'light';
    document.documentElement.dataset['theme'] = value;
    localStorage.setItem('studio-theme', value);
  }
  async refresh(quiet = false) {
    try {
      const [p, c, t, j, b, a, pr, s] = await Promise.all([
        this.api.projects(),
        this.api.request<Channel[]>('channels'),
        this.api.request<Topic[]>('trends'),
        this.api.request<Publication[]>('publications'),
        this.api.request<Budget>('budget'),
        this.api.request<Analytics>('analytics'),
        this.api.request<Provider[]>('providers'),
        this.api.request<Record<string, unknown>>('settings'),
      ]);
      if (!this.me()) return;
      this.projects.set(p);
      this.channels.set(c);
      this.topics.set(t);
      this.posts.set(j);
      this.budget.set(b);
      this.analytics.set(a);
      this.providers.set(pr);
      this.settings.set(s);
      if (this.selected() && !this.editing()) await this.loadDetail();
    } catch (e) {
      if (!quiet) this.fail(e);
    }
  }
  async run(action: () => Promise<void>) {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    this.notice.set('');
    try {
      await action();
      await this.refresh();
    } catch (e) {
      this.fail(e);
    } finally {
      this.busy.set(false);
    }
  }
  async submit() {
    if (this.studio.invalid) return;
    const data = { ...this.studio.getRawValue(), topic_id: this.sourceTopic() } as Create;
    const hash = JSON.stringify(data);
    if (hash !== this.submitHash) {
      this.submitHash = hash;
      this.submitKey = crypto.randomUUID();
    }
    await this.run(async () => {
      const p = await this.api.create(data, this.submitKey);
      this.submitHash = '';
      this.studio.controls.idea.reset();
      this.sourceTopic.set(undefined);
      await this.router.navigate(['/projects', p.id]);
      await this.loadDetail();
    });
  }
  seedIdea(t: Topic) {
    this.sourceTopic.set(t.id);
    this.studio.controls.idea.setValue(t.title);
    this.studio.controls.content_type.setValue(t.url ? 'educational' : 'fiction');
    void this.router.navigate(['/studio']);
  }
  discover() {
    return this.run(async () => {
      await this.api.request('trends/discover', 'POST', {});
      this.notice.set('Topic discovery finished.');
    });
  }
  action(verb: string) {
    const p = this.selected();
    if (!p) return;
    return this.run(async () => {
      await this.api.request('projects/' + p.id + '/' + verb, 'POST', {
        version: p.version,
        reason: this.reason.value,
      });
      this.reason.reset();
      this.notice.set('Project updated.');
    });
  }
  edit() {
    this.sceneDrafts = (this.selected()?.scenes || []).map((v) => ({ ...v }));
    this.editing.set(true);
  }
  save() {
    const p = this.selected();
    if (!p) return;
    return this.run(async () => {
      await this.api.request('projects/' + p.id + '/storyboard', 'PATCH', {
        version: p.version,
        scenes: this.sceneDrafts,
      });
      this.editing.set(false);
      this.notice.set('New revision queued.');
    });
  }
  regenerate(scene: string) {
    const p = this.selected();
    if (!p) return;
    return this.run(async () => {
      await this.api.request('projects/' + p.id + '/scenes/' + scene + '/regenerate', 'POST', {
        version: p.version,
      });
    });
  }
  schedule() {
    const p = this.selected();
    if (!p || !this.time.value) return;
    return this.run(async () => {
      await this.api.request('projects/' + p.id + '/schedule', 'POST', {
        version: p.version,
        platform: this.platform.value,
        scheduled_at: new Date(this.time.value).toISOString(),
      });
      this.notice.set('Development delivery scheduled.');
    });
  }
  addChannel() {
    return this.run(async () => {
      await this.api.request('channels', 'POST', {
        name: this.channelName.value,
        niche: this.niche.value,
        timezone: this.zone.value,
      });
      this.channelName.reset();
      this.niche.reset();
    });
  }
  scheduledCount() {
    return this.posts().filter((x) => x.status === 'SCHEDULED' || x.status === 'REMOTE_SCHEDULED')
      .length;
  }
  settingKeys() {
    return Object.keys(this.settings());
  }
  lunarExample() {
    this.sourceTopic.set(undefined);
    this.studio.controls.idea.setValue('Why does the Moon always show us the same face?');
    this.studio.controls.content_type.setValue('educational');
  }
  state(s: string) {
    return s.toLowerCase().replaceAll('_', ' ');
  }
}
bootstrapApplication(Studio, { providers: [provideRouter([{ path: '**', children: [] }])] }).catch(
  (e) => console.error(e),
);
