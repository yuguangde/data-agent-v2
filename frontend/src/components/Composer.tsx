import { SendOutlined, StopFilled } from '@ant-design/icons';
import { Button, Input, Tooltip } from 'antd';
import { memo, useState } from 'react';

import { useChatStore } from '../store/useChatStore';

function Composer() {
  const [value, setValue] = useState('');
  const streaming = useChatStore((s) => s.streaming);
  const send = useChatStore((s) => s.send);
  const stop = useChatStore((s) => s.stop);

  const submit = () => {
    const text = value.trim();
    if (!text || streaming) return;
    setValue('');
    void send(text);
  };

  return (
    <div className="composer">
      <div className="composer-inner">
        <div className="composer-box">
          <Input.TextArea
            variant="borderless"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            autoSize={{ minRows: 1, maxRows: 8 }}
            placeholder="输入问题，例如：统计各城市近三个月的销售趋势"
            onPressEnter={(e) => {
              if (e.shiftKey || (e.nativeEvent as KeyboardEvent).isComposing) return;
              e.preventDefault();
              submit();
            }}
          />
          {streaming ? (
            <Tooltip title="停止生成">
              <Button
                danger
                type="primary"
                shape="circle"
                icon={<StopFilled />}
                onClick={stop}
                className="composer-send"
                style={{ width: 40, height: 40, borderRadius: 12 }}
              />
            </Tooltip>
          ) : (
            <Tooltip title="发送">
              <Button
                type="primary"
                shape="circle"
                icon={<SendOutlined />}
                onClick={submit}
                disabled={!value.trim()}
                className="composer-send"
                style={{ width: 40, height: 40, borderRadius: 12 }}
              />
            </Tooltip>
          )}
        </div>
        <div className="composer-hint">Enter 发送，Shift + Enter 换行</div>
      </div>
    </div>
  );
}

// The composer only depends on `streaming`, so memo keeps it from re-rendering
// on every streaming repaint of the chat area (avoids input lag while typing).
export default memo(Composer);
