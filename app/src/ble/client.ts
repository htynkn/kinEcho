/**
 * BLE 客户端：扫描 / 连接 / 读写配置 / 日志流。
 *
 * 用 react-native-ble-plx（需要 dev client 或正式构建，Expo Go 跑不了蓝牙）。
 * 只做 Android，权限按 API 31 前后分开申请。
 */
import {
  BleError,
  BleManager,
  Characteristic,
  Device,
  State,
  Subscription,
} from 'react-native-ble-plx';
import { PermissionsAndroid, Platform } from 'react-native';
import { toByteArray, fromByteArray } from 'base64-js';

import {
  DeviceInfo,
  INFO_UUID,
  LOG_UUID,
  RESULT_UUID,
  SERVICE_UUID,
  STATE_UUID,
  REQ_UUID,
  OP,
  frameByte,
  frameOp,
  frameText,
  frameWifi,
  parseState,
  utf8Decode,
} from './protocol';

export type ScanHit = {
  id: string;
  name: string;
  rssi: number | null;
};

export type BleStateEvent = { state: number; code: number };

const toBytes = (b64: string | null): Uint8Array =>
  b64 ? toByteArray(b64) : new Uint8Array();

export class KinechoBle {
  readonly manager = new BleManager();
  private device: Device | null = null;

  get connectedId(): string | null {
    return this.device?.id ?? null;
  }

  get connectedName(): string | null {
    return this.device?.name ?? this.device?.localName ?? null;
  }

  get isConnected(): boolean {
    return this.device !== null;
  }

  /** Android 12+ 用 BLUETOOTH_SCAN/CONNECT，11 及以下要精确定位权限 */
  async ensurePermissions(): Promise<boolean> {
    if (Platform.OS !== 'android') {
      return true;
    }
    const api = Number(Platform.Version);
    const wanted =
      api >= 31
        ? [
            PermissionsAndroid.PERMISSIONS.BLUETOOTH_SCAN,
            PermissionsAndroid.PERMISSIONS.BLUETOOTH_CONNECT,
          ]
        : [PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION];

    const result = await PermissionsAndroid.requestMultiple(wanted);
    return wanted.every((p) => result[p] === PermissionsAndroid.RESULTS.GRANTED);
  }

  onAdapterState(cb: (state: State) => void): Subscription {
    return this.manager.onStateChange(cb, true);
  }

  /** 扫 8 秒；按服务 UUID 过滤，老固件也用名字兜底 */
  async scan(onHit: (hit: ScanHit) => void, durationMs = 8000): Promise<void> {
    const ok = await this.ensurePermissions();
    if (!ok) {
      throw new Error('没有蓝牙权限，请在系统设置里允许“附近的设备”');
    }

    const seen = new Set<string>();
    this.manager.startDeviceScan(
      [SERVICE_UUID],
      { allowDuplicates: false },
      (error: BleError | null, device: Device | null) => {
        if (error) {
          return;
        }
        if (!device) {
          return;
        }
        const name = device.name ?? device.localName ?? '';
        if (!name.startsWith('KinEcho')) {
          return;
        }
        if (seen.has(device.id)) {
          return;
        }
        seen.add(device.id);
        onHit({ id: device.id, name, rssi: device.rssi });
      },
    );

    await new Promise((r) => setTimeout(r, durationMs));
    this.manager.stopDeviceScan();
  }

  stopScan(): void {
    this.manager.stopDeviceScan();
  }

  async connect(id: string): Promise<void> {
    this.manager.stopDeviceScan();
    try {
      this.manager.cancelDeviceConnection(id).catch(() => undefined);
    } catch {
      /* 没连上过会抛，忽略 */
    }
    const dev = await this.manager.connectToDevice(id, { timeout: 10000 });
    this.device = await dev.discoverAllServicesAndCharacteristics();
    // 大 MTU 让 Wi-Fi 口令 + SSID 一帧写完；设备侧上限 247
    await this.device.requestMTU(247).catch(() => undefined);
  }

  async disconnect(): Promise<void> {
    const dev = this.device;
    this.device = null;
    if (dev) {
      await this.manager.cancelDeviceConnection(dev.id).catch(() => undefined);
    }
  }

  monitorDisconnect(cb: (error: BleError | null) => void): Subscription {
    const id = this.connectedId;
    return this.manager.onDeviceDisconnected(id ?? '', cb);
  }

  private async read(uuid: string): Promise<Uint8Array> {
    if (!this.device) {
      throw new Error('还没连接设备');
    }
    const ch = await this.device.readCharacteristicForService(SERVICE_UUID, uuid);
    return toBytes(ch.value);
  }

  private async write(bytes: Uint8Array): Promise<void> {
    if (!this.device) {
      throw new Error('还没连接设备');
    }
    await this.device.writeCharacteristicWithResponseForService(
      SERVICE_UUID,
      REQ_UUID,
      fromByteArray(bytes),
    );
  }

  async readInfo(): Promise<DeviceInfo> {
    const text = utf8Decode(await this.read(INFO_UUID));
    try {
      return JSON.parse(text) as DeviceInfo;
    } catch {
      return {};
    }
  }

  async readResult(): Promise<string> {
    return utf8Decode(await this.read(RESULT_UUID));
  }

  monitorState(cb: (ev: BleStateEvent) => void): Subscription {
    if (!this.device) {
      throw new Error('还没连接设备');
    }
    return this.device.monitorCharacteristicForService(
      SERVICE_UUID,
      STATE_UUID,
      (error: BleError | null, ch: Characteristic | null) => {
        if (error || !ch?.value) {
          return;
        }
        cb(parseState(toBytes(ch.value)));
      },
    );
  }

  monitorLog(cb: (text: string) => void): Subscription {
    if (!this.device) {
      throw new Error('还没连接设备');
    }
    return this.device.monitorCharacteristicForService(
      SERVICE_UUID,
      LOG_UUID,
      (error: BleError | null, ch: Characteristic | null) => {
        if (error || !ch?.value) {
          return;
        }
        const bytes = toBytes(ch.value);
        // 固件帧首字节 0x01 表示"日志文本分片"
        const body = bytes[0] === 0x01 ? bytes.subarray(1) : bytes;
        cb(utf8Decode(body));
      },
    );
  }

  // ---------------------------------------------------------- 命令

  setWifi(ssid: string, pass: string) {
    return this.write(frameWifi(ssid, pass));
  }

  setServer(url: string) {
    return this.write(frameText(OP.SET_SERVER, url));
  }

  setCode(code: string) {
    return this.write(frameText(OP.SET_CODE, code));
  }

  setVolume(pct: number) {
    return this.write(frameByte(OP.SET_VOLUME, pct));
  }

  setLed(pct: number) {
    return this.write(frameByte(OP.SET_LED, pct));
  }

  setLogLevel(level: number) {
    return this.write(frameByte(OP.SET_LOG, level));
  }

  apply() {
    return this.write(frameOp(OP.APPLY));
  }

  clear() {
    return this.write(frameOp(OP.CLEAR));
  }

  ping() {
    return this.write(frameOp(OP.GET));
  }

  reboot() {
    return this.write(frameOp(OP.REBOOT));
  }

  destroy(): void {
    this.manager.destroy();
  }
}

/** 全局单例：整个 App 只开一个 BleManager（开多个会抢设备） */
export const ble = new KinechoBle();
