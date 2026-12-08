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

  const items: CollapseProps['items'] = [];

  if (plan.length > 0) {
    items.push({
      key: 'plan',
      label: (
        <PanelLabel icon={<OrderedListOutlined />} text="执行计划" count={plan.length} />
      ),
      children: (
        <ol className="plan-list">
          {plan.map((p) => (
            <li key={p.id}>{p.description}</li>
          ))}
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

  return <Collapse ghost size="small" items={items} className="process-panel" />;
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
      {steps.map((s) => (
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
            </div>
            {s.output ? <pre className="trace-code">{s.output}</pre> : null}
          </div>
        </div>
      ))}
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
