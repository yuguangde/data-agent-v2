import {
  BarChartOutlined,
  CheckSquareOutlined,
  FileTextOutlined,
} from '@ant-design/icons';
import { useEffect, useRef } from 'react';

import type { Conversation } from '../api/types';
import { useChatStore } from '../store/useChatStore';
import BrandMark from './BrandMark';
import MessageBubble from './MessageBubble';

const EXAMPLES = [
  {
    icon: <BarChartOutlined />,
    query: '哪个产品类别的总收入最高？',
    hint: '聚合与排序',
  },
  {
    icon: <FileTextOutlined />,
    query: '加载 sales.csv 并展示每月销售额',
    hint: '文件分析',
  },
  {
    icon: <CheckSquareOutlined />,
    query: '检查数据质量并指出潜在问题',
    hint: '数据质量',
  },
];

export default function MessageList({ conversation }: { conversation?: Conversation }) {
  const send = useChatStore((s) => s.send);
  const bottomRef = useRef<HTMLDivElement>(null);
  const messages = conversation?.messages ?? [];

  useEffect(() => {
    if (messages.length > 0) {
      bottomRef.current?.scrollIntoView();
    }
  });

  if (!conversation) {
    return (
      <div className="welcome">
        <div className="welcome-mark">
          <BrandMark size={52} withWordmark={false} />
        </div>
        <h1 className="welcome-title">从一句话开始，让数据开口</h1>
        <p className="welcome-sub">
          用自然语言查询 SQLite、分析 CSV。智能体会规划步骤、调用工具，并把推理过程逐步展示给你。
        </p>
        <div className="welcome-examples">
          {EXAMPLES.map((ex) => (
            <button
              key={ex.query}
              type="button"
              className="example-card"
              onClick={() => void send(ex.query)}
            >
              <span className="example-icon">{ex.icon}</span>
              <span className="example-text">
                <span className="example-q">{ex.query}</span>
                <span className="example-hint">{ex.hint}</span>
              </span>
            </button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="message-list">
      {messages.map((m) => (
        <MessageBubble key={m.id} message={m} />
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
