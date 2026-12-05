/**
 * 服务端 API（parent 面：管理员口令换会话 cookie）
 *
 * 交互和原来的 H5 完全一样，只是没有了网页：
 *   POST   /api/v1/session            口令 → 会话 cookie（Android 上由系统的 cookie jar 记着）
 *   GET    /api/v1/devices            设备列表
 *   POST   /api/v1/devices/pair_code  生成一次性配对码（填到设备蓝牙配置里）
 *   GET    /api/v1/messages           留言列表
 *   POST   /api/v1/messages?direction=down  上传一段 WAV
 *   GET    /api/v1/messages/{id}/audio      下载音频
 *   POST   /api/v1/messages/{id}/played     标记已听
 *   DELETE /api/v1/messages/{id}            删除一条
 *   GET    /api/v1/status                   待播/待听统计
 */
import { Directory, File, Paths } from 'expo-file-system';

export type Message = {
  id: number;
  device: string;
  direction: 'up' | 'down';
  mime: string;
  size: number;
  duration_ms: number;
  sample_rate: number;
  channels: number;
  created_at: number;
  played_at: number | null;
};

export type DeviceRow = {
  id: string;
  online?: boolean;
  last_seen?: number | null;
  pending_to_device?: number;
  pending_to_parent?: number;
  bytes?: number;
  claimed?: boolean;
  [key: string]: unknown;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export class KinechoApi {
  constructor(private baseUrl: string) {}

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/+$/, '')}${path}`;
  }

  private async request(path: string, init: RequestInit = {}): Promise<Response> {
    const res = await fetch(this.url(path), {
      ...init,
      headers: { Accept: 'application/json', ...(init.headers ?? {}) },
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = (await res.json()) as { detail?: string };
        if (body?.detail) {
          detail = body.detail;
        }
      } catch {
        /* 非 JSON 错误体，保留状态码 */
      }
      throw new ApiError(res.status, detail);
    }
    return res;
  }

  async health(): Promise<boolean> {
    try {
      const res = await this.request('/api/v1/health');
      return res.ok;
    } catch {
      return false;
    }
  }

  async login(password: string): Promise<void> {
    await this.request('/api/v1/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  }

  async logout(): Promise<void> {
    await this.request('/api/v1/session', { method: 'DELETE' }).catch(() => undefined);
  }

  async sessionAlive(): Promise<boolean> {
    try {
      await this.request('/api/v1/session');
      return true;
    } catch {
      return false;
    }
  }

  async devices(): Promise<DeviceRow[]> {
    const res = await this.request('/api/v1/devices');
    const body = (await res.json()) as { devices?: DeviceRow[] };
    return body.devices ?? [];
  }

  async pairCode(): Promise<{ code: string; ttl_s: number }> {
    const res = await this.request('/api/v1/devices/pair_code', { method: 'POST' });
    return (await res.json()) as { code: string; ttl_s: number };
  }

  async messages(limit = 100): Promise<Message[]> {
    const res = await this.request(`/api/v1/messages?limit=${limit}`);
    const body = (await res.json()) as { messages?: Message[] };
    return body.messages ?? [];
  }

  /** 上行给设备的一条留言（WAV 字节直接当 body） */
  async sendWav(wav: Uint8Array): Promise<Message> {
    const res = await this.request('/api/v1/messages?direction=down', {
      method: 'POST',
      headers: { 'Content-Type': 'audio/wav' },
      body: wav as unknown as BodyInit,
    });
    const body = (await res.json()) as { message: Message };
    return body.message;
  }

  /** 下载音频到缓存文件，返回本地 uri（ExoPlayer 播本地文件，不用带 cookie） */
  async downloadAudio(msg: Message): Promise<string> {
    const res = await this.request(`/api/v1/messages/${msg.id}/audio`);
    const buf = new Uint8Array(await res.arrayBuffer());
    const dir = new Directory(Paths.cache, 'kinecho');
    if (!dir.exists) {
      dir.create({ intermediates: true });
    }
    const file = new File(dir, `msg-${msg.id}.wav`);
    if (file.exists) {
      file.delete();
    }
    file.create();
    file.write(buf);
    return file.uri;
  }

  async markPlayed(id: number): Promise<void> {
    await this.request(`/api/v1/messages/${id}/played`, { method: 'POST' });
  }

  async deleteMessage(id: number): Promise<void> {
    await this.request(`/api/v1/messages/${id}`, { method: 'DELETE' });
  }

  /** 清空某设备全部留言（服务端同时删文件） */
  async clearMessages(device: string): Promise<number> {
    const res = await this.request(`/api/v1/messages?device=${encodeURIComponent(device)}`, {
      method: 'DELETE',
    });
    const body = (await res.json()) as { deleted?: number };
    return body.deleted ?? 0;
  }

  async status(): Promise<unknown> {
    const res = await this.request('/api/v1/status');
    return res.json();
  }
}
