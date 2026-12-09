import { Button, Checkbox, Input, Radio } from 'antd';
import { useState } from 'react';

import type { Message } from '../api/types';
import { useChatStore } from '../store/useChatStore';

/**
 * Renders a finite-choice clarifying question as a radio (single) or checkbox
 * (multi) picker plus an optional free-text fallback. Submitting posts the
 * selection as the next user turn on the same thread and continues the run.
 */
export default function ClarificationPicker({
  threadId,
  message,
}: {
  threadId: string;
  message: Message;
}) {
  const answerClarification = useChatStore((s) => s.answerClarification);
  const streaming = useChatStore((s) => s.streaming);
  const [selected, setSelected] = useState<string[]>([]);
  const [other, setOther] = useState('');

  const clarification = message.clarification;
  if (!clarification || clarification.options.length === 0) return null;

  const { options, multi } = clarification;
  const custom = other.trim();
  // Join the picked options and any free-text answer with the separator the
  // backend/agent expects, so the next turn reads as one natural reply.
  const answer = [...selected, ...(custom ? [custom] : [])].join('、');
  const disabled = answer.length === 0 || streaming;

  const submit = () => {
    if (disabled) return;
    void answerClarification(threadId, message.id, answer);
  };

  return (
    <div className="clarify-picker">
      <div className="clarify-options">
        {multi ? (
          <Checkbox.Group
            value={selected}
            onChange={(values) => setSelected(values.map(String))}
            options={options}
          />
        ) : (
          <Radio.Group value={selected[0]} onChange={(e) => setSelected([String(e.target.value)])}>
            {options.map((opt) => (
              <Radio key={opt} value={opt}>
                {opt}
              </Radio>
            ))}
          </Radio.Group>
        )}
      </div>
      <Input
        value={other}
        onChange={(e) => setOther(e.target.value)}
        onPressEnter={submit}
        placeholder="其他(可自行输入)"
        allowClear
      />
      <div className="clarify-actions">
        <Button type="primary" onClick={submit} disabled={disabled}>
          提交
        </Button>
      </div>
    </div>
  );
}
