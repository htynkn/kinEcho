import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import {
  ActivityIndicator,
  Dialog,
  Portal,
  Appbar,
  Button,
  Card,
  Divider,
  HelperText,
  List,
  SegmentedButtons,
  Snackbar,
  Surface,
  Text,
  TextInput,
  useTheme,
} from 'react-native-paper';
import Slider from '@react-native-community/slider';
import type { Subscription } from 'react-native-ble-plx';

import { ble, ScanHit } from '../../src/ble/client';
import { DeviceInfo, LOG_LEVELS, STATE, STATE_LABEL } from '../../src/ble/protocol';

/**
 * 蓝牙配置页：扫描 → 连接 → 改 Wi-Fi/服务端/配对码/音量/灯亮度/日志等级 → 应用。
 * 所有状态都以设备为准：连上先读 INFO，操作结果读 RESULT，过程靠 STATE 通知。
 */
export default function DeviceScreen() {
  const theme = useTheme();
  const [scanning, setScanning] = useState(false);
  const [hits, setHits] = useState<ScanHit[]>([]);
  const [connected, setConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<DeviceInfo | null>(null);
  const [statusText, setStatusText] = useState('未连接');
  const [resultText, setResultText] = useState('');
  const [logs, setLogs] = useState('');
  const [snack, setSnack] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);

  const [ssid, setSsid] = useState('');
  const [pass, setPass] = useState('');
  const [server, setServer] = useState('');
  const [code, setCode] = useState('');
  const [volume, setVolume] = useState(70);
  const [led, setLed] = useState(80);
  const [logLevel, setLogLevel] = useState('3');

  const subs = useRef<Subscription[]>([]);
  const logRef = useRef<React.ComponentRef<typeof ScrollView> | null>(null);

  const dropSubs = useCallback(() => {
    subs.current.forEach((s) => s.remove());
    subs.current = [];
  }, []);

  const refreshInfo = useCallback(async () => {
    const i = await ble.readInfo();
    setInfo(i);
    if (i.ssid) setSsid(i.ssid);
    if (i.url) setServer(i.url);
    if (typeof i.vol === 'number') setVolume(i.vol);
    if (typeof i.led === 'number') setLed(i.led);
    if (typeof i.log === 'number') setLogLevel(String(i.log));
  }, []);

  const watch = useCallback(async () => {
    dropSubs();
    subs.current.push(
      ble.monitorState(async (ev) => {
        setStatusText(STATE_LABEL[ev.state] ?? `状态 ${ev.state}`);
        if (ev.state === STATE.ERROR || ev.state === STATE.DONE || ev.state === STATE.CLEARED) {
          try {
            setResultText(await ble.readResult());
          } catch {
            /* 读不到就算了，STATE 已经说明了大概 */
          }
          refreshInfo().catch(() => undefined);
        }
      }),
    );
    subs.current.push(
      ble.monitorLog((chunk) => {
        setLogs((prev) => {
          const next = prev + chunk;
          return next.length > 12000 ? next.slice(next.length - 12000) : next;
        });
      }),
    );
    await ble.ping().catch(() => undefined);
    await refreshInfo().catch(() => undefined);
  }, [dropSubs, refreshInfo]);

  const connect = useCallback(
    async (hit: ScanHit) => {
      setBusy(true);
      try {
        await ble.connect(hit.id);
        setConnected(true);
        setStatusText(`已连接 ${hit.name}`);
        await watch();
      } catch (err) {
        setSnack(err instanceof Error ? err.message : '连接失败');
      } finally {
        setBusy(false);
      }
    },
    [watch],
  );

  const disconnect = useCallback(async () => {
    dropSubs();
    await ble.disconnect();
    setConnected(false);
    setInfo(null);
    setStatusText('未连接');
  }, [dropSubs]);

  const scan = useCallback(async () => {
    setScanning(true);
    setHits([]);
    setSnack('');
    try {
      await ble.scan((hit) => setHits((prev) => (prev.some((h) => h.id === hit.id) ? prev : [...prev, hit])));
    } catch (err) {
      setSnack(err instanceof Error ? err.message : '扫描失败');
    } finally {
      setScanning(false);
    }
  }, []);

  const guard = useCallback(
    async (fn: () => Promise<void>, ok?: string) => {
      setBusy(true);
      try {
        await fn();
        if (ok) setSnack(ok);
      } catch (err) {
        setSnack(err instanceof Error ? err.message : '操作失败');
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  const applyAll = useCallback(async () => {
    if (ssid.trim()) {
      await ble.setWifi(ssid.trim(), pass);
    }
    if (server.trim()) {
      await ble.setServer(server.trim());
    }
    if (code.trim()) {
      await ble.setCode(code.trim().toUpperCase());
    }
    await ble.apply();
  }, [ssid, pass, server, code]);

  useEffect(() => {
    if (!connected) {
      return;
    }
    const sub = ble.manager.onDeviceDisconnected(ble.connectedId ?? '', () => {
      setConnected(false);
      setStatusText('连接已断开');
      dropSubs();
    });
    return () => sub.remove();
  }, [connected, dropSubs]);

  return (
    <View style={styles.flex}>
      <Appbar.Header>
        <Appbar.Content title="蓝牙配置" />
        {connected ? (
          <Appbar.Action icon="bluetooth-off" onPress={disconnect} />
        ) : (
          <Appbar.Action icon="bluetooth-connect" onPress={scan} disabled={scanning} />
        )}
      </Appbar.Header>

      <ScrollView contentContainerStyle={styles.content}>
        <Card mode="elevated">
          <Card.Title
            title="1. 连接设备"
            subtitle="设备上同时按住两个键 5 秒进入蓝牙配置；语音留言仍走 Wi-Fi"
          />
          <Card.Content>
            {scanning ? (
              <View style={styles.row}>
                <ActivityIndicator />
                <Text style={styles.spacer}>正在扫描 KinEcho-XXX…</Text>
              </View>
            ) : (
              <Button mode="contained-tonal" icon="magnify" onPress={scan}>
                扫描附近设备
              </Button>
            )}

            {hits.length === 0 && !scanning ? (
              <HelperText type="info" visible>
                没扫到？确认设备是琥珀色三闪状态，并且手机蓝牙已打开。
              </HelperText>
            ) : null}

            {hits.map((hit) => (
              <List.Item
                key={hit.id}
                title={hit.name}
                description={`信号 ${hit.rssi ?? '?'} dBm`}
                left={(props) => <List.Icon {...props} icon="bluetooth" />}
                right={(props) => <List.Icon {...props} icon="chevron-right" />}
                onPress={() => connect(hit)}
                disabled={busy}
              />
            ))}

            {connected ? (
              <>
                <Divider style={styles.gap} />
                <List.Item
                  title={`已连接：${info?.name ?? ble.connectedName ?? ''}`}
                  description={`状态：${statusText}`}
                  left={(props) => <List.Icon {...props} icon="link-variant" />}
                />
              </>
            ) : null}
          </Card.Content>
        </Card>

        {connected ? (
          <>
            <Card mode="elevated" style={styles.gap}>
              <Card.Title title="2. 网络与配对" subtitle="改完点最下面的“应用配置”" />
              <Card.Content>
                <TextInput
                  label="Wi-Fi 名称"
                  value={ssid}
                  onChangeText={setSsid}
                  mode="outlined"
                  autoCapitalize="none"
                />
                <TextInput
                  label="Wi-Fi 密码"
                  value={pass}
                  onChangeText={setPass}
                  mode="outlined"
                  secureTextEntry
                  style={styles.input}
                />
                <TextInput
                  label="服务端地址"
                  value={server}
                  onChangeText={setServer}
                  mode="outlined"
                  autoCapitalize="none"
                  placeholder="http://192.168.1.10:8000 或 https://你的域名"
                  style={styles.input}
                />
                <TextInput
                  label="配对码"
                  value={code}
                  onChangeText={setCode}
                  mode="outlined"
                  autoCapitalize="characters"
                  placeholder="在“设置”页生成，形如 ABCD-EFGH"
                  style={styles.input}
                />
                <HelperText type="info" visible>
                  已配对过的设备不用再填配对码，直接应用即可。
                </HelperText>
              </Card.Content>
            </Card>

            <Card mode="elevated" style={styles.gap}>
              <Card.Title title="3. 音量与灯光" subtitle="拖动即时生效并保存到设备" />
              <Card.Content>
                <Text variant="labelLarge">音量 {volume}%</Text>
                <Slider
                  minimumValue={0}
                  maximumValue={100}
                  step={5}
                  value={volume}
                  onValueChange={setVolume}
                  onSlidingComplete={(v) =>
                    guard(async () => {
                      await ble.setVolume(Math.round(v));
                    })
                  }
                  minimumTrackTintColor={theme.colors.primary}
                />

                <Text variant="labelLarge">灯亮度 {led}%</Text>
                <Slider
                  minimumValue={0}
                  maximumValue={100}
                  step={5}
                  value={led}
                  onValueChange={setLed}
                  onSlidingComplete={(v) =>
                    guard(async () => {
                      await ble.setLed(Math.round(v));
                    })
                  }
                  minimumTrackTintColor={theme.colors.primary}
                />

                <Text variant="labelLarge" style={styles.input}>
                  设备日志等级
                </Text>
                <SegmentedButtons
                  value={logLevel}
                  onValueChange={(v) => {
                    setLogLevel(v);
                    guard(async () => {
                      await ble.setLogLevel(Number(v));
                    });
                  }}
                  buttons={LOG_LEVELS.map((label, i) => ({ value: String(i), label }))}
                  density="small"
                />
              </Card.Content>
            </Card>

            <View style={styles.gap}>
              <Button
                mode="contained"
                icon="check"
                loading={busy}
                disabled={busy}
                onPress={() => guard(applyAll, '已提交配置，看下面日志确认结果')}
              >
                应用配置
              </Button>
              <Button
                mode="outlined"
                icon="refresh"
                style={styles.input}
                onPress={() => guard(refreshInfo)}
              >
                重新读取设备配置
              </Button>
              <Button
                mode="text"
                icon="delete-forever"
                textColor={theme.colors.error}
                style={styles.input}
                disabled={busy}
                onPress={() => setConfirmClear(true)}
              >
                恢复出厂设置
              </Button>
            </View>

            <Card mode="elevated" style={styles.gap}>
              <Card.Title title="设备日志" subtitle={resultText || statusText || '—'} />
              <Card.Content>
                <Surface style={styles.logBox} elevation={0}>
                  <ScrollView
                    ref={logRef}
                    onContentSizeChange={() => logRef.current?.scrollToEnd({ animated: false })}
                  >
                    <Text variant="bodySmall" style={styles.logText}>
                      {logs || '（等设备输出日志…先连上设备并保持这个页面）'}
                    </Text>
                  </ScrollView>
                </Surface>
              </Card.Content>
            </Card>
          </>
        ) : null}
      </ScrollView>

      <Portal>
        <Dialog visible={confirmClear} onDismiss={() => setConfirmClear(false)}>
          <Dialog.Icon icon="alert" />
          <Dialog.Title>恢复出厂设置？</Dialog.Title>
          <Dialog.Content>
            <Text variant="bodyMedium">
              会清掉设备里的 Wi-Fi、服务端地址和配对令牌，之后要重新配对。
            </Text>
          </Dialog.Content>
          <Dialog.Actions>
            <Button onPress={() => setConfirmClear(false)}>取消</Button>
            <Button
              onPress={() => {
                setConfirmClear(false);
                guard(async () => {
                  await ble.clear();
                }, '已清空设备配置');
              }}
            >
              清空
            </Button>
          </Dialog.Actions>
        </Dialog>
      </Portal>

      <Snackbar visible={!!snack} onDismiss={() => setSnack('')} duration={4000}>
        {snack}
      </Snackbar>
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  content: { padding: 12, paddingBottom: 40 },
  gap: { marginTop: 12 },
  input: { marginTop: 12 },
  row: { flexDirection: 'row', alignItems: 'center' },
  spacer: { marginLeft: 8 },
  logBox: {
    height: 180,
    padding: 8,
    borderRadius: 8,
    backgroundColor: '#F5F2F7',
  },
  logText: { fontFamily: 'monospace' },
});
