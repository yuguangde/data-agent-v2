import { InboxOutlined } from '@ant-design/icons';
import {
  Form,
  Input,
  Modal,
  Space,
  Switch,
  Upload,
  message,
  type UploadFile,
} from 'antd';
import { useState } from 'react';

import { uploadSkill, type ManagedSkill } from '../api/skillStore';

const { Dragger } = Upload;

interface Props {
  open: boolean;
  onClose: () => void;
  onUploaded: (skill: ManagedSkill) => void;
}

export default function SkillUploadModal({ open, onClose, onUploaded }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  const reset = () => {
    setFile(null);
    setName('');
    setDescription('');
    setEnabled(true);
  };

  const close = () => {
    if (submitting) return;
    reset();
    onClose();
  };

  const submit = async () => {
    if (!file) {
      message.warning('请选择技能文件（.zip 或 .md）');
      return;
    }
    setSubmitting(true);
    try {
      const skill = await uploadSkill({ file, name, description, enabled });
      message.success(`技能「${skill.name}」上传成功`);
      reset();
      onUploaded(skill);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const fileList: UploadFile[] = file
    ? [{ uid: file.name, name: file.name, status: 'done' }]
    : [];

  return (
    <Modal
      title="上传技能"
      open={open}
      onCancel={close}
      onOk={submit}
      okText="上传"
      cancelText="取消"
      confirmLoading={submitting}
      destroyOnClose
      width={560}
    >
      <Space direction="vertical" size={16} style={{ width: '100%' }}>
        <Dragger
          accept=".zip,.md"
          maxCount={1}
          fileList={fileList}
          beforeUpload={(selected) => {
            setFile(selected);
            return false;
          }}
          onRemove={() => setFile(null)}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">点击或拖拽文件到此处</p>
          <p className="ant-upload-hint">
            支持技能目录压缩包 .zip（含一个 SKILL.md）或单个 .md 清单
          </p>
        </Dragger>

        <Form layout="vertical" style={{ width: '100%' }}>
          <Form.Item
            label="名称（可选，默认取 SKILL.md 前言中的 name）"
            style={{ marginBottom: 12 }}
          >
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="如 sales-forecast"
              allowClear
            />
          </Form.Item>
          <Form.Item label="描述（可选）" style={{ marginBottom: 12 }}>
            <Input.TextArea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              autoSize={{ minRows: 2, maxRows: 4 }}
              placeholder="默认取 SKILL.md 前言中的 description"
            />
          </Form.Item>
          <Form.Item label="启用" style={{ marginBottom: 0 }}>
            <Switch checked={enabled} onChange={setEnabled} />
          </Form.Item>
        </Form>
      </Space>
    </Modal>
  );
}
