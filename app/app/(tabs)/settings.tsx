import React, { useCallback, useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import {
  Appbar,
  Button,
  Card,
  Divider,
  HelperText,
  List,
  Snackbar,
  Text,
  TextInput,
} from 'react-native-paper';

import { DeviceRow } from '../../src/api/client';
import { useSettings } from '../../src/state/settings';

/**
 * 设置页：连服务端、登录、生成配对码、管理已配对设备。
 * 配对码是设备蓝牙配置里要填的那个一次性码（10 分钟有效）。
 */
export default function SettingsScreen() {
  const { serverUrl, device, loggedIn, api, login, logout, saveServer } = useSettings();

  const [url, setUrl] = useState(serverUrl);
  const [dev, setDev] = useState(device);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [snack, setSnack] = useState('');
  const [pair, setPair] = useState<{ code: string; ttl_s: number } | null>(null);
  const [devices, setDevices] = useState<DeviceRow[]>([]);

  const doLogin = useCallback(async () => {
    if (!url.trim() || !password) {
      setSnack('服务端地址和口令都要填');
      return;
    }
    setBusy(true);
    try {
      await login(url, password, dev);
      setPassword('');
      setSnack('登录成功');
      setDevices(await api.devices());
    } catch (err) {
      setSnack(err instanceof Error ? err.message : '登录失败');
    } finally {
      setBusy(false);
    }
  }, [api, dev, login, password, url]);

  const makeCode = useCallback(async () => {
    setBusy(true);
    try {
      setPair(await api.pairCode());
    } catch (err) {
      setSnack(err instanceof Error ? err.message : '生成配对码失败');
    } finally {
      setBusy(false);
    }
  }, [api]);

  const loadDevices = useCallback(async () => {
    setBusy(true);
    try {
      setDevices(await api.devices());
    } catch (err) {
      setSnack(err instanceof Error ? err.message : '读取设备失败');
    } finally {
      setBusy(false);
    }
  }, [api]);

  return (
    <View style={styles.flex}>
      <Appbar.Header>
        <Appbar.Content title="设置" />
      </Appbar.Header>

      <ScrollView contentContainerStyle={styles.content}>
        <Card mode="elevated">
          <Card.Title
            title="服务端"
            subtitle={loggedIn ? '已登录' : '填地址和口令后登录'}
          />
          <Card.Content>
            <TextInput
              label="服务端地址"
              value={url}
              onChangeText={setUrl}
              mode="outlined"
              autoCapitalize="none"
              placeholder="http://192.168.1.10:8000 或 https://你的域名"
            />
            <TextInput
              label="设备名"
              value={dev}
              onChangeText={setDev}
              mode="outlined"
              autoCapitalize="none"
              style={styles.input}
            />
            <TextInput
              label="管理员口令"
              value={password}
              onChangeText={setPassword}
              mode="outlined"
              secureTextEntry
              style={styles.input}
              placeholder="server/.env.local 里那个口令"
            />
            <HelperText type="info" visible>
              口令只用来换一次会话 cookie，存在手机的安全存储里。
            </HelperText>
          </Card.Content>
          <Card.Actions>
            <Button
              mode="contained"
              loading={busy}
              disabled={busy}
              onPress={doLogin}
            >
              {loggedIn ? '重新登录' : '登录'}
            </Button>
            {loggedIn ? (
              <Button onPress={() => saveServer(url, dev)}>只保存地址</Button>
            ) : null}
          </Card.Actions>
        </Card>

        {loggedIn ? (
          <>
            <Card mode="elevated" style={styles.gap}>
              <Card.Title
                title="添加设备"
                subtitle="配对码 10 分钟内有效，用一次就作废"
              />
              <Card.Content>
                {pair ? (
                  <List.Item
                    title={pair.code}
                    description={`有效期 ${Math.round(pair.ttl_s / 60)} 分钟 · 填到“蓝牙配置”页的配对码`}
                    left={(props) => <List.Icon {...props} icon="key-variant" />}
                  />
                ) : (
                  <Text variant="bodyMedium">还没生成</Text>
                )}
              </Card.Content>
              <Card.Actions>
                <Button mode="contained-tonal" loading={busy} onPress={makeCode}>
                  生成配对码
                </Button>
              </Card.Actions>
            </Card>

            <Card mode="elevated" style={styles.gap}>
              <Card.Title title="已配对设备" subtitle={`${devices.length} 台`} />
              <Card.Content>
                {devices.length === 0 ? (
                  <Text variant="bodyMedium">还没有设备认领过配对码</Text>
                ) : (
                  devices.map((d, i) => (
                    <View key={d.id}>
                      {i > 0 ? <Divider /> : null}
                      <List.Item
                        title={d.id}
                        description={
                          d.claimed === false ? '令牌已吊销' : d.last_seen ? '已配对' : '未上线'
                        }
                        left={(props) => <List.Icon {...props} icon="access-point" />}
                      />
                    </View>
                  ))
                )}
              </Card.Content>
              <Card.Actions>
                <Button onPress={loadDevices} loading={busy}>
                  刷新
                </Button>
              </Card.Actions>
            </Card>

            <Button mode="outlined" style={styles.gap} onPress={logout}>
              退出登录
            </Button>
          </>
        ) : null}
      </ScrollView>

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
});
