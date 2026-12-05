/**
 * 蓝牙配置协议（与固件 ap/ke_ble.c 一一对应）
 *
 * 广播名：KinEcho-XXX（XXX 由设备 MAC 低 12 位算出来，一台设备固定）
 * 服务：0xFE00
 *   0xFE01 REQ     写：命令帧，首字节是 op
 *   0xFE02 STATE   读/通知：[状态, 错误码]
 *   0xFE03 INFO    读：JSON（当前配置）
 *   0xFE04 RESULT  读：上一次操作的中文结果
 *   0xFE05 LOG     通知：首字节 0x01 + 日志文本（可能在一行中间切断）
 */

export const BASE_UUID = '-0000-1000-8000-00805f9b34fb';

export const SERVICE_UUID = `0000fe00${BASE_UUID}`;
export const REQ_UUID = `0000fe01${BASE_UUID}`;
export const STATE_UUID = `0000fe02${BASE_UUID}`;
export const INFO_UUID = `0000fe03${BASE_UUID}`;
export const RESULT_UUID = `0000fe04${BASE_UUID}`;
export const LOG_UUID = `0000fe05${BASE_UUID}`;

export const OP = {
  SET_WIFI: 1,
  SET_SERVER: 2,
  SET_CODE: 3,
  SET_VOLUME: 4,
  SET_LED: 5,
  APPLY: 6,
  GET: 7,
  REBOOT: 8,
  CLEAR: 9,
  SET_LOG: 10,
} as const;

export const STATE = {
  IDLE: 0,
  CONNECTING: 1,
  WIFI_OK: 2,
  CLAIMING: 3,
  DONE: 4,
  ERROR: 5,
  CLEARED: 6,
} as const;

export const STATE_LABEL: Record<number, string> = {
  0: '空闲',
  1: '正在连接 Wi-Fi…',
  2: 'Wi-Fi 已连接',
  3: '正在向服务器配对…',
  4: '配置完成',
  5: '出错了',
  6: '配置已清空',
};

export const LOG_LEVELS = ['关', '错误', '警告', '信息', '调试'] as const;

export type DeviceInfo = {
  name?: string;
  dev?: string;
  ssid?: string;
  url?: string;
  paired?: number;
  vol?: number;
  led?: number;
  log?: number;
  mtu?: number;
};

/** UTF-8 编码（不依赖 TextEncoder，Hermes 上更稳） */
export function utf8Encode(text: string): Uint8Array {
  const out: number[] = [];
  for (const ch of text) {
    const cp = ch.codePointAt(0) ?? 0;
    if (cp < 0x80) {
      out.push(cp);
    } else if (cp < 0x800) {
      out.push(0xc0 | (cp >> 6), 0x80 | (cp & 0x3f));
    } else if (cp < 0x10000) {
      out.push(0xe0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
    } else {
      out.push(
        0xf0 | (cp >> 18),
        0x80 | ((cp >> 12) & 0x3f),
        0x80 | ((cp >> 6) & 0x3f),
        0x80 | (cp & 0x3f),
      );
    }
  }
  return new Uint8Array(out);
}

/** UTF-8 解码（日志里全是中文，必须自己解） */
export function utf8Decode(bytes: Uint8Array): string {
  let out = '';
  let i = 0;
  while (i < bytes.length) {
    const b = bytes[i++];
    if (b < 0x80) {
      out += String.fromCharCode(b);
    } else if (b >= 0xc0 && b < 0xe0 && i < bytes.length) {
      out += String.fromCharCode(((b & 0x1f) << 6) | (bytes[i++] & 0x3f));
    } else if (b >= 0xe0 && b < 0xf0 && i + 1 < bytes.length) {
      out += String.fromCharCode(
        ((b & 0x0f) << 12) | ((bytes[i] & 0x3f) << 6) | (bytes[++i] & 0x3f),
      );
      i++;
    } else if (b >= 0xf0 && i + 2 < bytes.length) {
      const cp =
        ((b & 0x07) << 18) |
        ((bytes[i] & 0x3f) << 12) |
        ((bytes[i + 1] & 0x3f) << 6) |
        (bytes[i + 2] & 0x3f);
      i += 3;
      out += String.fromCodePoint(cp);
    } else {
      out += '?';
    }
  }
  return out;
}

/** REQ 帧：SET_WIFI = op ssid_len ssid pass_len pass */
export function frameWifi(ssid: string, pass: string): Uint8Array {
  const s = utf8Encode(ssid);
  const p = utf8Encode(pass);
  const out = new Uint8Array(3 + s.length + p.length);
  out[0] = OP.SET_WIFI;
  out[1] = s.length;
  out.set(s, 2);
  out[2 + s.length] = p.length;
  out.set(p, 3 + s.length);
  return out;
}

export function frameText(op: number, text: string): Uint8Array {
  const t = utf8Encode(text);
  const out = new Uint8Array(1 + t.length);
  out[0] = op;
  out.set(t, 1);
  return out;
}

export function frameByte(op: number, value: number): Uint8Array {
  return new Uint8Array([op, value & 0xff]);
}

export function frameOp(op: number): Uint8Array {
  return new Uint8Array([op]);
}

export function parseState(bytes: Uint8Array): { state: number; code: number } {
  return { state: bytes[0] ?? 0, code: bytes[1] ?? 0 };
}
