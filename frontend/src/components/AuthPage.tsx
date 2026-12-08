import { LockOutlined, UserOutlined } from '@ant-design/icons';
import { Alert, Button, Form, Input } from 'antd';
import { useState } from 'react';

import { useAuthStore } from '../store/useAuthStore';
import BrandMark from './BrandMark';

type Mode = 'login' | 'register';

interface FormValues {
  username: string;
  password: string;
  confirm?: string;
}

export default function AuthPage() {
  const [mode, setMode] = useState<Mode>('login');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form] = Form.useForm<FormValues>();

  const login = useAuthStore((s) => s.login);
  const register = useAuthStore((s) => s.register);

  const switchMode = (next: Mode) => {
    if (next === mode) return;
    setMode(next);
    setError(null);
    form.resetFields();
  };

  const onFinish = async (values: FormValues) => {
    setError(null);
    setSubmitting(true);
    try {
      if (mode === 'login') {
        await login(values.username.trim(), values.password);
      } else {
        await register(values.username.trim(), values.password);
      }
    } catch (err) {
      setError((err as Error).message || '操作失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="auth-brand">
          <BrandMark size={46} />
        </div>
        <h1 className="auth-title">{mode === 'login' ? '登录数据智能体' : '创建账号'}</h1>
        <p className="auth-sub">
          {mode === 'login'
            ? '使用你的账号登录，开始用自然语言分析数据。'
            : '注册后即可查询数据库、分析 CSV 与使用技能。'}
        </p>

        <div className="auth-switch" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'login'}
            className={`auth-switch-btn${mode === 'login' ? ' is-active' : ''}`}
            onClick={() => switchMode('login')}
          >
            登录
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'register'}
            className={`auth-switch-btn${mode === 'register' ? ' is-active' : ''}`}
            onClick={() => switchMode('register')}
          >
            注册
          </button>
        </div>

        {error && (
          <Alert type="error" showIcon message={error} className="auth-alert" />
        )}

        <Form form={form} layout="vertical" onFinish={onFinish} requiredMark={false}>
          <Form.Item
            name="username"
            label="用户名"
            rules={[
              { required: true, message: '请输入用户名' },
              { min: 3, max: 50, message: '用户名长度为 3–50 个字符' },
              {
                pattern: /^[a-zA-Z0-9_.-]+$/,
                message: '仅支持字母、数字及 _ . -',
              },
            ]}
          >
            <Input
              size="large"
              prefix={<UserOutlined />}
              placeholder="用户名"
              autoComplete="username"
              allowClear
            />
          </Form.Item>

          <Form.Item
            name="password"
            label="密码"
            rules={[{ required: true, message: '请输入密码' }, { min: 6, message: '密码至少 6 位' }]}
          >
            <Input.Password
              size="large"
              prefix={<LockOutlined />}
              placeholder="密码"
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            />
          </Form.Item>

          {mode === 'register' && (
            <Form.Item
              name="confirm"
              label="确认密码"
              dependencies={['password']}
              rules={[
                { required: true, message: '请再次输入密码' },
                ({ getFieldValue }) => ({
                  validator(_, value) {
                    if (!value || getFieldValue('password') === value) {
                      return Promise.resolve();
                    }
                    return Promise.reject(new Error('两次输入的密码不一致'));
                  },
                }),
              ]}
            >
              <Input.Password
                size="large"
                prefix={<LockOutlined />}
                placeholder="确认密码"
                autoComplete="new-password"
              />
            </Form.Item>
          )}

          <Button
            type="primary"
            htmlType="submit"
            size="large"
            block
            loading={submitting}
            className="auth-submit"
          >
            {mode === 'login' ? '登录' : '注册并登录'}
          </Button>
        </Form>
      </div>
    </div>
  );
}
