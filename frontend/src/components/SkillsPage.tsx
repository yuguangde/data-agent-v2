import {
  DeleteOutlined,
  DownloadOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  Button,
  Empty,
  Popconfirm,
  Space,
  Switch,
  Table,
  Typography,
  message,
  type TableProps,
} from 'antd';
import { useCallback, useEffect, useState } from 'react';

import {
  deleteSkill,
  downloadSkill,
  listManagedSkills,
  setSkillEnabled,
  type ManagedSkill,
} from '../api/skillStore';
import SkillUploadModal from './SkillUploadModal';

const { Title, Text } = Typography;

export default function SkillsPage() {
  const [skills, setSkills] = useState<ManagedSkill[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [modalOpen, setModalOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setSkills(await listManagedSkills());
    } catch (err) {
      message.error(`加载技能列表失败：${(err as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = async (skill: ManagedSkill, enabled: boolean) => {
    setBusyId(skill.id);
    try {
      const updated = await setSkillEnabled(skill.id, enabled);
      setSkills((prev) => prev.map((s) => (s.id === skill.id ? updated : s)));
      message.success(enabled ? '已启用' : '已停用');
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusyId(null);
    }
  };

  const download = async (skill: ManagedSkill) => {
    try {
      const blob = await downloadSkill(skill.id);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = skill.file_name || 'skill.zip';
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const remove = async (skill: ManagedSkill) => {
    setBusyId(skill.id);
    try {
      await deleteSkill(skill.id);
      setSkills((prev) => prev.filter((s) => s.id !== skill.id));
      message.success('已删除');
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusyId(null);
    }
  };

  const columns: TableProps<ManagedSkill>['columns'] = [
    {
      title: '名称',
      dataIndex: 'name',
      width: 180,
      render: (name: string) => <Text strong>{name}</Text>,
    },
    {
      title: '描述',
      dataIndex: 'description',
      ellipsis: true,
      render: (desc: string) => desc || <Text type="secondary">—</Text>,
    },
    {
      title: '文件',
      dataIndex: 'file_name',
      width: 200,
      ellipsis: true,
      render: (file: string | null) =>
        file ? <Text code>{file}</Text> : <Text type="secondary">—</Text>,
    },
    {
      title: '状态',
      dataIndex: 'enabled',
      width: 110,
      render: (enabled: boolean, record: ManagedSkill) => (
        <Switch
          checked={enabled}
          loading={busyId === record.id}
          checkedChildren="启用"
          unCheckedChildren="停用"
          onChange={(value) => void toggle(record, value)}
        />
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 170,
      render: (value: string | null) => (value ? value.replace('T', ' ') : '—'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_: unknown, record: ManagedSkill) => (
        <Space size={4}>
          <Button
            type="text"
            icon={<DownloadOutlined />}
            onClick={() => void download(record)}
          />
          <Popconfirm
            title="删除该技能？"
            description="将同时删除 MinIO 中的原始文件"
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => void remove(record)}
          >
            <Button type="text" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const enabledCount = skills.filter((s) => s.enabled).length;

  return (
    <div className="skills-page">
      <div className="skills-inner">
        <div className="skills-head">
          <div className="skills-head-left">
            <Title level={4} className="skills-title">
              技能库
            </Title>
            <span className="skills-sub">
              上传与管理技能。原始文件存于 MinIO，元数据存于 PostgreSQL。
            </span>
            <div className="skills-stats">
              <span className="stat-chip">
                总数 <span className="stat-num">{skills.length}</span>
              </span>
              <span className="stat-chip">
                启用中 <span className="stat-num">{enabledCount}</span>
              </span>
            </div>
          </div>
          <Space>
            <Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading}>
              刷新
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setModalOpen(true)}>
              上传技能
            </Button>
          </Space>
        </div>

        <div className="skills-card">
          <Table<ManagedSkill>
            rowKey="id"
            loading={loading}
            columns={columns}
            dataSource={skills}
            pagination={false}
            scroll={{ x: 860 }}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="暂无技能，点击右上角「上传技能」"
                />
              ),
            }}
          />
        </div>
      </div>

      <SkillUploadModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        onUploaded={(skill) => {
          setSkills((prev) => [skill, ...prev.filter((s) => s.id !== skill.id)]);
          setModalOpen(false);
        }}
      />
    </div>
  );
}
