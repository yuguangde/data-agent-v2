import {
  CheckCircleFilled,
  CloseCircleFilled,
  LoadingOutlined,
  NodeIndexOutlined,
  OrderedListOutlined,
  SyncOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import { Collapse, Space, Tag } from 'antd';
import type { CollapseProps } from 'antd';
import type { ReactNode } from 'react';

import type { Message, StepState, ToolCall } from '../api/types';

export default function ProcessPanel({ message }: { message: Message }) {
  const plan = message.plan ?? [];
  const steps = message.steps ?? [];
  const toolCalls = message.toolCalls ?? [];

  if (plan.length === 0 && steps.length === 0 && toolCalls.length === 0) {
    return null;
  }

  const errored = message.status === 'error';
  const completed =
    !errored &&
    (message.planStatus === 'completed' ||
      (message.planStatus === undefined && message.status === 'done'));

  // Latest execution state per plan step id (last write wins).
  const stepByPlan = new Map<number, StepState>();
  for (const s of steps) stepByPlan.set(s.step_id, s);

  const doneSteps = plan.length
    ? plan.filter((p) => stepByPlan.get(p.id)?.status === 'done').length
    : steps.filter((s) => s.status === 'done').length;
  const totalSteps = plan.length || steps.length;

  const kind = errored ? 'error' : completed ? 'completed' : 'running';

  const items: CollapseProps['items'] = [];

  if (plan.length > 0) {
    items.push({
      key: 'plan',
      label: (
        <PanelLabel icon={<OrderedListOutlined />} text="执行计划" count={plan.length} />
      ),
      children: (
        <ol className="plan-list">
          {plan.map((p) => {
            const exec = stepByPlan.get(p.id);
            const state = !exec
              ? 'pending'
              : exec.status === 'running'
                ? 'running'
                : exec.ok === false
                  ? 'failed'
                  : 'done';
            return (
              <li key={p.id} className={`plan-item plan-item-${state}`}>
                <span className="plan-text">{p.description}</span>
                {state === 'running' && (
                  <LoadingOutlined spin className="plan-mark" />
                )}
                {state === 'done' && <CheckCircleFilled className="plan-mark" />}
                {state === 'failed' && <CloseCircleFilled className="plan-mark" />}
              </li>
            );
          })}
        </ol>
      ),
    });
  }

  if (steps.length > 0) {
    items.push({
      key: 'steps',
      label: (
        <PanelLabel icon={<NodeIndexOutlined />} text="执行过程" count={steps.length} />
      ),
      children: <StepsView steps={steps} />,
    });
  }

  if (toolCalls.length > 0) {
    items.push({
      key: 'tools',
      label: (
        <PanelLabel icon={<ToolOutlined />} text="工具调用" count={toolCalls.length} />
      ),
      children: <ToolsView toolCalls={toolCalls} />,
    });
  }

  return (
    <div className="process-wrap">
      <div className={`process-status process-status-${kind}`}>
        <span className="process-status-icon">
          {errored ? (
            <CloseCircleFilled />
          ) : completed ? (
            <CheckCircleFilled />
          ) : (
            <SyncOutlined spin />
          )}
        </span>
        <span className="process-status-text">
          {errored ? '执行已中断' : completed ? '执行完成' : '执行中'}
        </span>
        {!errored && totalSteps > 0 && (
          <span className="process-status-steps">
            {doneSteps}/{totalSteps} 步
          </span>
        )}
      </div>
      <Collapse ghost size="small" items={items} className="process-panel" />
    </div>
  );
}

function PanelLabel({ icon, text, count }: { icon: ReactNode; text: string; count: number }) {
  return (
    <Space size={6}>
      {icon}
      <span>{text}</span>
      <span className="trace-count">{count}</span>
    </Space>
  );
}

function StepsView({ steps }: { steps: StepState[] }) {
  return (
    <div className="trace-steps">
      {steps.map((s) => {
        const failed = s.status === 'done' && s.ok === false;
        const kind = s.status === 'running' ? 'running' : failed ? 'failed' : 'done';
        return (
          <div key={s.step_id} className={`trace-step trace-step-${s.status}`}>
            <div className="trace-rail">
              <span className="trace-dot">
                <StepStatus status={s.status} ok={s.ok} />
              </span>
            </div>
            <div className="trace-body">
              <div className="trace-head">
                <span className="trace-no">{String(s.step_id).padStart(2, '0')}</span>
                <span className="trace-desc">{s.description}</span>
                {s.tools_used && s.tools_used.length > 0 && (
                  <span className="trace-tools">
                    {s.tools_used.map((t) => (
                      <Tag key={t} color="geekblue">
                        {t}
                      </Tag>
                    ))}
                  </span>
                )}
                <span className={`trace-state trace-state-${kind}`}>
                  {kind === 'running' ? '进行中' : kind === 'failed' ? '失败' : '已完成'}
                </span>
              </div>
              {s.output ? <pre className="trace-code">{s.output}</pre> : null}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function ToolsView({ toolCalls }: { toolCalls: ToolCall[] }) {
  return (
    <div className="trace-tools-list">
      {toolCalls.map((t, i) => (
        <div key={t.id ?? `${t.name}-${i}`} className="trace-tool">
          <div className="trace-tool-head">
            <ToolOutlined style={{ color: 'var(--primary)' }} />
            <span className="trace-tool-name">{t.name}</span>
            <span className="trace-status">
              {t.status === 'running' ? (
                <LoadingOutlined spin style={{ color: 'var(--primary)' }} />
              ) : (
                <CheckCircleFilled style={{ color: 'var(--success)' }} />
              )}
            </span>
          </div>
          {t.args && Object.keys(t.args).length > 0 && (
            <pre className="trace-code">{JSON.stringify(t.args, null, 2)}</pre>
          )}
          {t.result !== undefined && <pre className="trace-code">{t.result}</pre>}
        </div>
      ))}
    </div>
  );
}

function StepStatus({ status, ok }: { status: StepState['status']; ok?: boolean }) {
  if (status === 'running') {
    return <SyncOutlined spin style={{ color: 'var(--primary)' }} />;
  }
  return ok === false ? (
    <CloseCircleFilled style={{ color: 'var(--danger)' }} />
  ) : (
    <CheckCircleFilled style={{ color: 'var(--success)' }} />
  );
}
