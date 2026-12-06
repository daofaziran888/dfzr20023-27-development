/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  // 动作所需现场证据字段；登记页按这些字段弹出办理表单。
  actionFields?: Record<string, string[]>
  // 每条记录的办理提示字段；列表页据此显示「再取样 / 在场样品核验 / 凭原编号回收」。
  guidanceField?: string
  // 列表为空时区分「暂无样品」与「读取失败」，不能用同一句文案。
  emptyHint?: string
  createHint?: string
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
