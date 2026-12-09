import {
  BarChartOutlined,
  CheckSquareOutlined,
  FileTextOutlined,
} from '@ant-design/icons';
import { useLayoutEffect, useRef } from 'react';

import type { Conversation } from '../api/types';
import { useChatStore } from '../store/useChatStore';
import BrandMark from './BrandMark';
import MessageBubble from './MessageBubble';

/** Distance (px) from the bottom still considered "pinned to the newest message". */
const STICK_THRESHOLD = 80;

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
  const listRef = useRef<HTMLDivElement>(null);
  // Whether the view is pinned to the bottom; updated on user scroll.
  const stick = useRef(true);
  const messages = conversation?.messages ?? [];
  const threadId = conversation?.threadId;

  // Re-pin to the bottom when switching conversations.
  useLayoutEffect(() => {
    stick.current = true;
  }, [threadId]);

  // Keep the newest content in view while tokens stream in, but never yank the
  // user down if they've scrolled up. Setting scrollTop directly (instead of
  // scrollIntoView every frame) avoids a forced layout on each token.
  useLayoutEffect(() => {
    const el = listRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  });

  const onScroll = () => {
    const el = listRef.current;
    if (!el) return;
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD;
  };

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
    <div className="message-list" ref={listRef} onScroll={onScroll}>
      {messages.map((m) => (
        <MessageBubble key={m.id} message={m} threadId={conversation.threadId} />
      ))}
    </div>
  );
}
