import type { TaskView, UiState } from '../integrationTypes'

export const CANCEL_UNCONFIRMED = '尚未确认原任务是否取消或扣款。请核实原任务与回执，期间请勿重新提交。'

export function isAuthoritativeCancellation(taskId: string | undefined, result?: TaskView | null): result is TaskView {
  return !!taskId && result?.task?.task_id === taskId && result.status === 'cancelled' &&
    result.task.status === 'cancelled' && Array.isArray(result.task.steps)
}

export function clearCancelledPreview(state: UiState | null, cancelled: TaskView): UiState | null {
  const selected = state?.task?.task
  if (!state || selected?.task.task_id !== cancelled.task.task_id || selected.revision > cancelled.revision) return state
  return {
    ...state,
    status: 'cancelled',
    message: '原任务已取消。',
    task: { task: cancelled, preview: null, challenge: null },
  }
}

export function preserveCancelledPreview(previous: UiState | null, next: UiState): UiState {
  const task = previous?.task?.task
  return task && isAuthoritativeCancellation(task.task.task_id, task)
    ? clearCancelledPreview(next, task) ?? next : next
}

export function cancellationMessage(taskId: string | undefined, result?: TaskView | null, before?: TaskView): string {
  if (!isAuthoritativeCancellation(taskId, result)) return CANCEL_UNCONFIRMED
  const previousStep = before?.task?.steps[0]
  const step = result.task.steps[0]
  if (
    before && before.task.task_id === taskId && before.status === 'waiting' &&
    result.revision === before.revision + 1 && before.task.steps.length === 1 &&
    result.task.steps.length === 1 && previousStep?.tool_name === 'transfer_money' &&
    previousStep.step_id === before.task.current_step_id &&
    ['waiting_confirmation', 'waiting_verification'].includes(previousStep.status) &&
    previousStep.result === null && previousStep.error_code === null &&
    step?.step_id === previousStep.step_id && step.tool_name === previousStep.tool_name &&
    step.status === 'cancelled' && step.result === null && step.error_code === null
  ) return '原转账任务已取消，本笔未扣款。'
  return result.task.steps.some(item => item.status === 'completed')
    ? '原任务已取消，已执行的步骤保留，请查看回执。'
    : '原任务已取消。资金状态请以原任务及回执为准。'
}
