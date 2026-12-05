<template>
  <section class="page release-page" data-testid="release-view">
    <header class="page-head">
      <div>
        <h2>桥面分幅放行办理</h2>
        <p class="page-desc">
          按西桥面 / 中间引导区 / 东幅分别登记复查结论与分幅移交；夜间窗口的现场引导资源每次仅一处，
          签字人按分幅移交单核对实际通过范围后签收，状态才从待复查流转到已移交，限制按实际放行范围解除，
          并同步完工验收交接清单。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="release-reload" type="button" @click="refresh">刷新状态</button>
      </div>
    </header>

    <div v-if="feedback" class="banner" :class="feedback.type" data-testid="release-feedback">
      {{ feedback.text }}
    </div>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">幅面总数</span>
        <strong class="stat-value">{{ state?.sections.length ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已放行 · 入口允许</span>
        <strong class="stat-value tone-ok">{{ state?.acceptance.summary.released_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">仍限行 · 入口禁止</span>
        <strong class="stat-value tone-bad">{{ state?.acceptance.summary.restricted_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">有效移交单</span>
        <strong class="stat-value">{{ state?.acceptance.summary.effective_handover_count ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待签收 / 转下轮</span>
        <strong class="stat-value tone-warn">
          {{ (state?.acceptance.summary.pending_sign_count ?? 0) + (state?.acceptance.summary.deferred_count ?? 0) }}
        </strong>
      </article>
    </div>

    <!-- 幅面状态板：限制与入口权限一目了然 -->
    <div class="section-board">
      <article
        v-for="s in state?.sections ?? []"
        :key="s.section_code"
        class="section-card"
        :data-status="s.traffic_status"
        :data-testid="`section-${s.section_code}`"
      >
        <div class="section-card-head">
          <h3>{{ s.section_name }}<span class="code-tag">{{ s.section_code }}</span></h3>
          <span class="badge" :class="badgeClass(s.entry_permission)">{{ s.traffic_status }} · {{ s.entry_permission }}</span>
        </div>
        <p class="muted small scope-master">{{ s.check_scope }}</p>
        <div class="scope-lines">
          <div v-for="sc in s.passed_scopes" :key="sc" class="scope-line pass">✓ {{ sc }}</div>
          <div v-for="b in s.blocked_scopes" :key="`${b.scope}-${b.conclusion}`" class="scope-line fail">
            ✗ {{ b.scope }}（{{ b.conclusion }}）
          </div>
          <div v-if="!s.passed_scopes.length && !s.blocked_scopes.length" class="muted small">暂无检测结论</div>
        </div>
        <p class="reason-line">{{ s.reason }}</p>
        <p v-if="s.effective_order_no" class="muted small">有效移交单：{{ s.effective_order_no }}</p>
      </article>
    </div>

    <div class="release-grid">
      <div class="col-main">
        <!-- ① 检测结论 -->
        <section class="panel" data-testid="panel-findings">
          <h3>① 检测结论登记</h3>
          <form class="form-grid" @submit.prevent="submitFinding">
            <label class="field">
              <span>幅面</span>
              <select v-model="findingForm.section" data-testid="finding-section">
                <option v-for="s in state?.sections ?? []" :key="s.section_code" :value="s.section_code">
                  {{ s.section_name }}
                </option>
              </select>
            </label>
            <label class="field grow">
              <span>检查范围（留空取该幅默认范围）</span>
              <input
                v-model="findingForm.scope"
                :placeholder="selectedSection?.check_scope ?? '检查范围'"
                data-testid="finding-scope"
              />
            </label>
            <label class="field">
              <span>结论</span>
              <select v-model="findingForm.conclusion" data-testid="finding-conclusion">
                <option value="通过">通过</option>
                <option value="不通过">不通过</option>
                <option value="待复查">待复查</option>
              </select>
            </label>
            <label class="field">
              <span>检测人</span>
              <input v-model="findingForm.inspector" data-testid="finding-inspector" />
            </label>
            <div class="form-actions">
              <button class="btn primary" type="submit" :disabled="busy" data-testid="submit-finding">登记结论</button>
            </div>
          </form>
          <div class="table-scroll mini">
            <table class="data-table">
              <thead>
                <tr><th>幅面</th><th>检查范围</th><th>结论</th><th>检测人</th><th>检测日期</th></tr>
              </thead>
              <tbody>
                <tr v-for="f in state?.findings ?? []" :key="f.id" :data-testid="`finding-${f.id}`">
                  <td>{{ f.section_name }}</td>
                  <td>{{ f.scope }}</td>
                  <td><span class="badge" :class="conclusionBadge(f.conclusion)">{{ f.conclusion }}</span></td>
                  <td>{{ f.inspector }}</td>
                  <td>{{ f.inspected_at }}</td>
                </tr>
                <tr v-if="!(state?.findings.length)">
                  <td colspan="5" class="empty-state">尚未登记检测结论</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- ② 移交申请 -->
        <section class="panel" data-testid="panel-application">
          <h3>② 分幅移交申请（重复登记幂等）</h3>
          <form class="form-grid" @submit.prevent="submitApplication">
            <label class="field">
              <span>幅面</span>
              <select v-model="appForm.section" data-testid="app-section">
                <option v-for="s in state?.sections ?? []" :key="s.section_code" :value="s.section_code">
                  {{ s.section_name }}
                </option>
              </select>
            </label>
            <label class="field grow">
              <span>申请编号（同一份申请必须沿用同一编号）</span>
              <input v-model="appForm.application_no" data-testid="app-no" />
            </label>
            <label class="field">
              <span>夜间窗口</span>
              <select v-model="appForm.window_id" data-testid="app-window">
                <option v-for="w in state?.windows ?? []" :key="w.window_id" :value="w.window_id">
                  {{ w.window_name }}
                </option>
              </select>
            </label>
            <label class="field">
              <span>申请人</span>
              <input v-model="appForm.applicant" data-testid="app-applicant" />
            </label>
            <div class="form-actions">
              <button class="btn primary" type="submit" :disabled="busy" data-testid="submit-application">
                登记移交申请
              </button>
              <button
                class="btn"
                type="button"
                :disabled="busy"
                data-testid="repeat-application"
                @click="submitApplication"
              >
                重复登记同一份申请（验证只生成一笔候选）
              </button>
            </div>
          </form>
        </section>

        <!-- ③ 局部移交与资源分配 -->
        <section class="panel" data-testid="panel-partial">
          <h3>③ 局部移交提交与引导资源分配（每窗口容量 1）</h3>
          <form class="form-grid" @submit.prevent="submitPartial">
            <label class="field">
              <span>夜间窗口</span>
              <select v-model="partialForm.window_id" data-testid="partial-window">
                <option v-for="w in state?.windows ?? []" :key="w.window_id" :value="w.window_id">
                  {{ w.window_name }}（引导 {{ w.used_slots }}/{{ w.guidance_capacity }}）
                </option>
              </select>
            </label>
            <label class="field grow">
              <span>局部移交批次号（同批次重投幂等）</span>
              <input v-model="partialForm.submission_no" data-testid="partial-no" />
            </label>
            <label class="field">
              <span>办理人</span>
              <input v-model="partialForm.actor" data-testid="partial-actor" />
            </label>
            <fieldset class="scope-checks">
              <legend>本次局部移交覆盖的可通幅面</legend>
              <label
                v-for="s in state?.sections ?? []"
                :key="s.section_code"
                class="check-chip"
                :class="{ blocked: !s.eligible }"
              >
                <input
                  type="checkbox"
                  :value="s.section_code"
                  v-model="partialSections"
                  :disabled="!s.eligible"
                  :data-testid="`partial-section-${s.section_code}`"
                />
                {{ s.section_name }}
                <span class="muted small">{{ s.eligible ? '复查合格' : '复查未通过，不可选' }}</span>
              </label>
            </fieldset>
            <div class="form-actions">
              <button class="btn primary" type="submit" :disabled="busy" data-testid="submit-partial">
                提交一次局部移交
              </button>
            </div>
          </form>
          <div v-if="lastAllocation" class="alloc-result" data-testid="allocation-result">
            <p class="alloc-line win">
              取得引导资源 · 待签收：{{ lastAllocation.allocated?.map((o: OrderBrief) => `${o.section_name} ${o.order_no}`).join('；') || '无' }}
            </p>
            <p class="alloc-line defer">
              转到下轮：{{ lastAllocation.deferred?.map((o: OrderBrief) => `${o.section_name} → ${o.next_window_id ?? '下一窗口'}`).join('；') || '无' }}
            </p>
            <p v-if="lastAllocation.already_handed?.length" class="alloc-line">
              已交区跳过、不重发：{{ lastAllocation.already_handed.map((o: OrderBrief) => o.section_name).join('、') }}
            </p>
          </div>
        </section>

        <!-- ④ 签收 -->
        <section class="panel" data-testid="panel-sign">
          <h3>④ 签字人按分幅移交单核对并签收</h3>
          <p class="muted small">
            签收时系统按该幅实际通过的检查范围核验；存在未通过范围一律拦截。
            西幅签字只覆盖西幅范围，不能解除东半幅伸缩缝未检完的东侧限制；同单重复签收不生成第二张有效单。
          </p>
          <div class="table-scroll mini">
            <table class="data-table">
              <thead>
                <tr>
                  <th>移交单号</th><th>幅面</th><th>窗口</th><th>状态</th>
                  <th>通过 / 放行范围</th><th>签字人 / 时间</th><th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="o in state?.orders ?? []" :key="o.id" :data-testid="`order-${o.id}`" :data-status="o.status">
                  <td class="nowrap">{{ o.order_no }}</td>
                  <td>{{ o.section_name }}</td>
                  <td>
                    {{ o.window_name }}
                    <br />
                    <span v-if="o.status === '转下轮' && o.next_window_id" class="muted small">→ {{ o.next_window_id }}</span>
                  </td>
                  <td><span class="badge" :class="orderBadge(o.status)">{{ o.status }}</span></td>
                  <td class="scope-cell">
                    {{ (o.released_scopes.length ? o.released_scopes : o.passed_scopes).join('、') || '—' }}
                  </td>
                  <td class="nowrap">
                    <template v-if="o.signer">{{ o.signer }}<br /><span class="muted small">{{ o.signed_at }}</span></template>
                    <span v-else class="muted">—</span>
                  </td>
                  <td class="row-actions">
                    <template v-if="o.status === '待签收'">
                      <input
                        v-model="signers[o.id]"
                        class="signer-input"
                        placeholder="签字人姓名"
                        :data-testid="`signer-${o.id}`"
                      />
                      <button class="link" type="button" :data-testid="`sign-${o.id}`" @click="sign(o)">
                        核对并签收
                      </button>
                    </template>
                    <button
                      v-else-if="o.status === '已移交'"
                      class="link"
                      type="button"
                      @click="focusTrace(o.section_code)"
                    >
                      回查签字/范围
                    </button>
                    <span v-else class="muted small">未取得资源</span>
                  </td>
                </tr>
                <tr v-if="!(state?.orders.length)">
                  <td colspan="7" class="empty-state">暂无分幅移交单，请先登记申请或提交局部移交</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- ⑤ 下一窗口 -->
        <section class="panel" data-testid="panel-next">
          <h3>⑤ 下一窗口办理余下合格区</h3>
          <form class="inline-form" @submit.prevent="submitNext">
            <label class="field">
              <span>办理窗口</span>
              <select v-model="nextWindowId" data-testid="next-window">
                <option v-for="w in state?.windows ?? []" :key="w.window_id" :value="w.window_id">
                  {{ w.window_name }}
                </option>
              </select>
            </label>
            <button class="btn primary" type="submit" :disabled="busy" data-testid="process-next">
              办理转下轮幅面
            </button>
            <span class="muted small">已移交幅面不会重发移交单；无递延队列时重复办理为空操作。</span>
          </form>
        </section>
      </div>

      <aside class="col-side">
        <!-- 窗口资源 -->
        <section class="panel" data-testid="panel-windows">
          <h3>夜间窗口 · 现场引导资源</h3>
          <div v-for="w in state?.windows ?? []" :key="w.window_id" class="window-card" :data-testid="`window-${w.window_id}`">
            <div class="window-head">
              <strong>{{ w.window_name }}</strong>
              <span class="badge" :class="w.used_slots >= w.guidance_capacity ? 'warn' : 'ok'">
                引导 {{ w.used_slots }}/{{ w.guidance_capacity }}
              </span>
            </div>
            <p class="muted small">{{ w.note }}</p>
            <ul class="window-orders">
              <li v-for="o in w.orders" :key="o.id">
                {{ o.section_name }} ·
                <span :class="`text-${orderBadge(o.status)}`">{{ o.status }}</span>
                <span class="muted small">（{{ o.order_no }}）</span>
              </li>
              <li v-if="!w.orders.length" class="muted small">本窗口暂无单据</li>
            </ul>
          </div>
        </section>

        <!-- 完工验收交接 -->
        <section class="panel" data-testid="panel-acceptance">
          <h3>完工验收交接清单</h3>
          <template v-if="state?.acceptance">
            <div v-if="state.acceptance.summary.first_effective_order" class="first-effective" data-testid="first-effective">
              🏁 最先取得有效移交：
              <strong>{{ state.acceptance.summary.first_effective_order.section_name }}</strong>
              <span class="muted small">
                （{{ state.acceptance.summary.first_effective_order.order_no }}，
                {{ state.acceptance.summary.first_effective_order.signer }} 签收）
              </span>
            </div>
            <div v-if="state.acceptance.summary.deferred_sections.length" class="chip-row">
              <span class="muted small">转到下轮：</span>
              <span
                v-for="d in state.acceptance.summary.deferred_sections"
                :key="`${d.order_no}-${d.next_window_id}`"
                class="chip warn"
              >{{ d.section_name }} → {{ d.next_window_id }}</span>
            </div>
            <div v-if="state.acceptance.summary.restricted_sections.length" class="chip-row">
              <span class="muted small">仍限行：</span>
              <span
                v-for="r in state.acceptance.summary.restricted_sections"
                :key="r.section_code"
                class="chip bad"
                :title="r.reason"
              >{{ r.section_name }} · {{ r.entry_permission }}</span>
            </div>
            <div class="table-scroll mini">
              <table class="data-table">
                <thead><tr><th>验收编号</th><th>交接结论与实际放行范围</th><th>验收负责人</th></tr></thead>
                <tbody>
                  <tr v-for="c in state.acceptance.checklist" :key="c.id" :data-testid="`checklist-${c.id}`">
                    <td class="nowrap">{{ c.验收编号 }}</td>
                    <td>{{ c.验收结论 }}</td>
                    <td class="nowrap">{{ c.负责人 }}</td>
                  </tr>
                  <tr v-if="!state.acceptance.checklist.length">
                    <td colspan="3" class="empty-state">有效签收后自动同步到完工验收交接清单</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </section>

        <!-- 回查 -->
        <section class="panel" data-testid="panel-trace">
          <h3>旧签字 / 实际放行范围回查</h3>
          <label class="field trace-filter">
            <span>按幅面筛选</span>
            <select v-model="traceSection" data-testid="trace-section" @change="loadTrace">
              <option value="">全部幅面</option>
              <option v-for="s in state?.sections ?? []" :key="s.section_code" :value="s.section_code">
                {{ s.section_name }}
              </option>
            </select>
          </label>
          <h4>签字记录（单独回查）</h4>
          <ul class="trace-list">
            <li
              v-for="sg in traceSignatures"
              :key="sg.id"
              :data-testid="`signature-${sg.id}`"
            >
              <strong>{{ sg.signer }}</strong>
              <span class="muted small"> · {{ sg.signature_no }} · {{ sg.signed_at }}</span>
              <br />
              <span class="muted small">{{ sg.section_name }}：{{ (sg.released_scopes ?? []).join('、') }}</span>
            </li>
            <li v-if="!traceSignatures.length" class="muted small">暂无签字记录</li>
          </ul>
          <h4>实际放行范围（单独回查）</h4>
          <ul class="trace-list">
            <li v-for="rs in traceScopes" :key="rs.id" :data-testid="`scope-record-${rs.id}`">
              <span class="scope-line pass">✓ {{ rs.scope }}</span>
              <span class="muted small">（{{ rs.section_name }} / {{ rs.order_no }} / {{ rs.signer }}）</span>
            </li>
            <li v-if="!traceScopes.length" class="muted small">暂无放行范围记录</li>
          </ul>
        </section>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { releaseApi } from '@/api/release-api'
import type { OrderBrief, ReleaseState, Row } from '@/api/release-api'

const state = ref<ReleaseState | null>(null)
const trace = ref<{ signatures: Row[]; release_scopes: Row[] } | null>(null)
const traceSection = ref('')
const feedback = ref<{ type: 'ok' | 'err'; text: string } | null>(null)
const busy = ref(false)
const lastAllocation = ref<Row | null>(null)
const signers = reactive<Record<number, string>>({})

const findingForm = reactive({ section: 'WEST', scope: '', conclusion: '通过', inspector: '桥面检测员' })
const appForm = reactive({
  section: 'WEST',
  application_no: 'HY-WEST-20261205-01',
  window_id: 'WIN-20261205-NIGHT',
  applicant: '检测班长',
})
const partialForm = reactive({
  window_id: 'WIN-20261205-NIGHT',
  submission_no: 'PARTIAL-UI-01',
  actor: '值班长',
})
const partialSections = ref<string[]>(['WEST', 'MID'])
const nextWindowId = ref('WIN-20261206-NIGHT')

const selectedSection = computed(() =>
  state.value?.sections.find((item) => item.section_code === findingForm.section) ?? null,
)
const traceSignatures = computed<Row[]>(() => trace.value?.signatures ?? state.value?.signatures ?? [])
const traceScopes = computed<Row[]>(() => trace.value?.release_scopes ?? state.value?.release_scopes ?? [])

let feedbackTimer: ReturnType<typeof setTimeout> | undefined
function notify(type: 'ok' | 'err', text: string) {
  feedback.value = { type, text }
  if (feedbackTimer) clearTimeout(feedbackTimer)
  feedbackTimer = setTimeout(() => {
    feedback.value = null
  }, 7000)
}

async function reload() {
  state.value = await releaseApi.state()
}

async function loadTrace() {
  if (!traceSection.value) {
    trace.value = null
    return
  }
  trace.value = await releaseApi.trace(traceSection.value)
}

async function refresh() {
  await reload()
  await loadTrace()
}

/** 统一执行动作：业务拒绝（ok=false）给出原因，网络错误抛出到横幅。 */
async function runAction(action: () => Promise<Row>): Promise<Row | null> {
  busy.value = true
  let result: Row | null = null
  try {
    result = await action()
    if (result && result.ok === false) {
      notify('err', result.message || '操作被业务规则拒绝')
    } else {
      notify('ok', result?.message || '操作完成')
    }
  } catch (error) {
    notify('err', error instanceof Error ? error.message : '请求失败')
  } finally {
    busy.value = false
    await refresh()
  }
  return result
}

async function submitFinding() {
  await runAction(() =>
    releaseApi.registerFinding({
      section: findingForm.section,
      scope: findingForm.scope.trim(),
      conclusion: findingForm.conclusion,
      inspector: findingForm.inspector,
    }),
  )
  findingForm.scope = ''
}

async function submitApplication() {
  await runAction(() => releaseApi.registerApplication({ ...appForm }))
}

async function submitPartial() {
  if (!partialSections.value.length) {
    notify('err', '请至少勾选一个复查合格的可通幅面')
    return
  }
  const result = await runAction(() =>
    releaseApi.submitPartial({ ...partialForm, sections: [...partialSections.value] }),
  )
  if (result?.ok) lastAllocation.value = result
}

async function submitNext() {
  const result = await runAction(() =>
    releaseApi.processWindow({ window_id: nextWindowId.value, actor: '验收值班长' }),
  )
  if (result?.ok) lastAllocation.value = result
}

async function sign(order: OrderBrief) {
  const signer = signers[order.id]?.trim() || '验收签字人'
  const result = await runAction(() => releaseApi.signOrder(order.id, { signer }))
  if (result?.ok) delete signers[order.id]
}

function focusTrace(sectionCode: string) {
  traceSection.value = sectionCode
  void loadTrace()
  document.querySelector('[data-testid="panel-trace"]')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

function badgeClass(entryPermission: string): string {
  return entryPermission === '允许进入' ? 'ok' : 'bad'
}
function conclusionBadge(conclusion: string): string {
  if (conclusion === '通过') return 'ok'
  if (conclusion === '不通过') return 'bad'
  return 'warn'
}
function orderBadge(status: string): string {
  if (status === '已移交') return 'ok'
  if (status === '待签收') return 'warn'
  if (status === '转下轮') return 'defer'
  return 'muted'
}

onMounted(() => {
  void refresh()
})
</script>

<style scoped>
.release-page {
  --ok-bg: #e7f4ec;
  --ok-fg: #15803d;
  --bad-bg: #fdecea;
  --bad-fg: #b42318;
  --warn-bg: #fdf3e0;
  --warn-fg: #9a6700;
  --defer-bg: #e8f0fe;
  --defer-fg: #1d4ed8;
}
.banner {
  border-radius: 10px;
  padding: 10px 14px;
  margin: 10px 0 14px;
  font-size: 13px;
  border: 1px solid transparent;
}
.banner.ok {
  background: var(--ok-bg);
  color: var(--ok-fg);
  border-color: #b7dfc6;
}
.banner.err {
  background: var(--bad-bg);
  color: var(--bad-fg);
  border-color: #f3c2bd;
}
.tone-ok { color: var(--ok-fg); }
.tone-bad { color: var(--bad-fg); }
.tone-warn { color: var(--warn-fg); }
.muted { color: var(--muted); }
.small { font-size: 12px; }
.nowrap { white-space: nowrap; }

.section-board {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 12px;
  margin: 14px 0;
}
.section-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  border-top: 4px solid #94a3b8;
}
.section-card[data-status='已放行'] { border-top-color: #22c55e; }
.section-card[data-status='限行'] { border-top-color: #ef4444; }
.section-card[data-status='待移交'] { border-top-color: #f59e0b; }
.section-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}
.section-card-head h3 { margin: 0; font-size: 17px; }
.code-tag {
  margin-left: 8px;
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
  background: #f1f5f9;
  border-radius: 5px;
  padding: 2px 6px;
}
.scope-master { margin: 0 0 8px; }
.scope-lines { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.scope-line { font-size: 12.5px; line-height: 1.5; }
.scope-line.pass { color: var(--ok-fg); }
.scope-line.fail { color: var(--bad-fg); }
.reason-line { font-size: 12.5px; color: #334155; margin: 6px 0 0; line-height: 1.55; }

.badge {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.badge.ok { background: var(--ok-bg); color: var(--ok-fg); }
.badge.bad { background: var(--bad-bg); color: var(--bad-fg); }
.badge.warn { background: var(--warn-bg); color: var(--warn-fg); }
.badge.defer { background: var(--defer-bg); color: var(--defer-fg); }
.badge.muted { background: #f1f5f9; color: #475569; }
.text-ok { color: var(--ok-fg); font-weight: 600; }
.text-bad { color: var(--bad-fg); font-weight: 600; }
.text-warn { color: var(--warn-fg); font-weight: 600; }
.text-defer { color: var(--defer-fg); font-weight: 600; }
.text-muted { color: #475569; }

.release-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(300px, 1fr);
  gap: 14px;
  align-items: start;
}
.col-main, .col-side { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
}
.panel h3 { margin: 0 0 10px; font-size: 16px; }
.panel h4 { margin: 12px 0 6px; font-size: 13px; color: #344e40; }

.form-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-bottom: 12px;
}
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.field.grow { flex: 1 1 220px; }
.field input, .field select, .inline-form select, .signer-input, .trace-filter select {
  font: inherit;
  font-size: 13px;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px 10px;
  background: #fff;
  color: #192e27;
  min-width: 120px;
}
.form-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.scope-checks {
  flex-basis: 100%;
  border: 1px dashed var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.scope-checks legend { font-size: 12px; color: var(--muted); padding: 0 6px; }
.check-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 5px 12px;
  cursor: pointer;
  background: #fafdfb;
}
.check-chip.blocked { opacity: 0.55; cursor: not-allowed; background: #f6f6f6; }
.inline-form { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.trace-filter { margin-bottom: 4px; }
.trace-filter select { min-width: 160px; }

.table-scroll.mini { border-radius: 8px; }
.table-scroll.mini .data-table th,
.table-scroll.mini .data-table td { padding: 8px 9px; font-size: 12.5px; }
.scope-cell { min-width: 16em; max-width: 26em; }
.signer-input { width: 110px; min-height: 32px; padding: 4px 8px; font-size: 12px; margin-right: 6px; }

.alloc-result {
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid var(--border);
  font-size: 13px;
}
.alloc-line { margin: 4px 0; }
.alloc-line.win { color: var(--ok-fg); font-weight: 600; }
.alloc-line.defer { color: var(--defer-fg); font-weight: 600; }

.window-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: #fafdfb;
}
.window-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.window-card p { margin: 6px 0; }
.window-orders { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; }

.first-effective {
  background: var(--ok-bg);
  color: var(--ok-fg);
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 13px;
  margin-bottom: 8px;
}
.chip-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 8px; }
.chip { border-radius: 999px; padding: 2px 10px; font-size: 12px; font-weight: 600; }
.chip.warn { background: var(--warn-bg); color: var(--warn-fg); }
.chip.bad { background: var(--bad-bg); color: var(--bad-fg); }

.trace-list { list-style: none; margin: 0 0 6px; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.trace-list li {
  border-left: 3px solid #708c70;
  background: #fafbf9;
  border-radius: 0 8px 8px 0;
  padding: 7px 10px;
  font-size: 12.5px;
  line-height: 1.5;
}

@media (max-width: 1080px) {
  .release-grid { grid-template-columns: 1fr; }
}
</style>
