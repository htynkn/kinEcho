/**
 * 全局设置：服务端地址、管理员口令、默认设备名。
 *
 * 口令存在 expo-secure-store（Android 走 Keystore 加密），不写 AsyncStorage；
 * 服务端会话是 cookie，换个手机就得重新登录一次——这正是单家庭私有服务想要的效果。
 */
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import * as SecureStore from 'expo-secure-store';

import { KinechoApi } from '../api/client';

const KEY_URL = 'kinecho.server';
const KEY_PASS = 'kinecho.password';
const KEY_DEVICE = 'kinecho.device';

type Ctx = {
  ready: boolean;
  serverUrl: string;
  device: string;
  loggedIn: boolean;
  api: KinechoApi;
  saveServer: (url: string, device: string) => Promise<void>;
  login: (url: string, password: string, device: string) => Promise<void>;
  logout: () => Promise<void>;
  /** 服务端回 401（会话过期/被踢）时调用：只改本地状态，不去删口令 */
  markLoggedOut: () => void;
};

const SettingsContext = createContext<Ctx | null>(null);

export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const [serverUrl, setServerUrl] = useState('');
  const [device, setDevice] = useState('kinecho');
  const [loggedIn, setLoggedIn] = useState(false);

  useEffect(() => {
    (async () => {
      const [url, dev, pass] = await Promise.all([
        SecureStore.getItemAsync(KEY_URL),
        SecureStore.getItemAsync(KEY_DEVICE),
        SecureStore.getItemAsync(KEY_PASS),
      ]);
      if (url) {
        setServerUrl(url);
      }
      if (dev) {
        setDevice(dev);
      }
      // App 重启后会话 cookie 多半还在（同一个进程内），先探一下
      if (url && pass) {
        const api = new KinechoApi(url);
        setLoggedIn(await api.sessionAlive());
      }
      setReady(true);
    })();
  }, []);

  const api = useMemo(() => new KinechoApi(serverUrl || 'http://127.0.0.1:8000'), [serverUrl]);

  const saveServer = useCallback(async (url: string, dev: string) => {
    const clean = url.trim().replace(/\/+$/, '');
    setServerUrl(clean);
    setDevice(dev.trim() || 'kinecho');
    await SecureStore.setItemAsync(KEY_URL, clean);
    await SecureStore.setItemAsync(KEY_DEVICE, dev.trim() || 'kinecho');
  }, []);

  const login = useCallback(
    async (url: string, password: string, dev: string) => {
      const clean = url.trim().replace(/\/+$/, '');
      const client = new KinechoApi(clean);
      await client.login(password);
      await SecureStore.setItemAsync(KEY_PASS, password);
      await saveServer(clean, dev);
      setLoggedIn(true);
    },
    [saveServer],
  );

  const logout = useCallback(async () => {
    await api.logout();
    await SecureStore.deleteItemAsync(KEY_PASS);
    setLoggedIn(false);
  }, [api]);

  const markLoggedOut = useCallback(() => setLoggedIn(false), []);

  const value = useMemo(
    () => ({
      ready,
      serverUrl,
      device,
      loggedIn,
      api,
      saveServer,
      login,
      logout,
      markLoggedOut,
    }),
    [ready, serverUrl, device, loggedIn, api, saveServer, login, logout, markLoggedOut],
  );

  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

export function useSettings(): Ctx {
  const ctx = useContext(SettingsContext);
  if (!ctx) {
    throw new Error('useSettings 必须在 SettingsProvider 里用');
  }
  return ctx;
}
