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
  /** 列表“当前状态”列读取的字段，默认 status。 */
  displayField?: string
  /** 旧记录缺少业务状态字段时的展示缺省值。 */
  displayFallback?: string
  /** 动作需要补充的业务参数，例如登记读数需要读数。 */
  actionFields?: Record<string, string[]>
  /** 动作只在某些显示状态下出现，避免把不可执行的动作摆出来。 */
  actionStates?: Record<string, string[]>
  /** 动作对应的状态字段；缺省按记录 status 判断。 */
  actionFieldByAction?: Record<string, string>
  /** 统计卡片口径：field + values 为空时统计全部。 */
  stats?: { label: string; field?: string; values?: string[] }[]
  /** 记录由动作自动生成，不提供登记入口。 */
  generated?: boolean
  /** 是否提供已办班次详情入口。 */
  shiftDetail?: boolean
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
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
