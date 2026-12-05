import React, { useCallback, useRef, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import { router, useFocusEffect } from 'expo-router';
import {
  ActivityIndicator,
  Appbar,
  Button,
  Card,
  Dialog,
  Divider,
  IconButton,
  List,
  Portal,
  Snackbar,
  Text,
  useTheme,
} from 'react-native-paper';
import { AudioModule, AudioPlayer, createAudioPlayer, useAudioStream } from 'expo-audio';
import { File } from 'expo-file-system';

import { ApiError, Message } from '../../src/api/client';
import { useSettings } from '../../src/state/settings';

const MIN_SAMPLES = 3200; // 0.2 s @16k，太短的当误触

/**
 * 留言页：这是原来 H5 的“按住说话 / 播放 / 删除”，现在换成 App。
 * 录音用 expo-audio 的 AudioStream 直接写 16 kHz 单声道 WAV——
 * 和固件上传格式、设备播放格式完全一致，服务端不需要转码。
 */
export default function MessagesScreen() {
  const theme = useTheme();
  const { api, loggedIn, device, markLoggedOut } = useSettings();
  const { stream } = useAudioStream({ sampleRate: 16000, channels: 1, encoding: 'int16' });

  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [recording, setRecording] = useState(false);
  const [sending, setSending] = useState(false);
  const [snack, setSnack] = useState('');
  const [preparing, setPreparing] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const player = useRef<AudioPlayer | null>(null);

  const fail = useCallback(
    (err: unknown, fallback: string) => {
      if (err instanceof ApiError && err.status === 401) {
        markLoggedOut();
        setSnack('登录已过期，请到“设置”重新登录');
        return;
      }
      setSnack(err instanceof Error ? err.message : fallback);
    },
    [markLoggedOut],
  );

  const refresh = useCallback(
    async (quiet = false) => {
      if (!loggedIn) {
        setMessages([]);
        return;
      }
      if (!quiet) {
        setLoading(true);
      }
      try {
        setMessages(await api.messages());
      } catch (err) {
        fail(err, '读取留言失败');
      } finally {
        setLoading(false);
      }
    },
    [api, fail, loggedIn],
  );

  // 停留在这个页面时每 5 秒刷一次；退出页面就停，避免后台空转
  useFocusEffect(
    useCallback(() => {
      refresh();
      const timer = setInterval(() => refresh(true), 5000);
      return () => clearInterval(timer);
    }, [refresh]),
  );

  const clearAll = useCallback(async () => {
    try {
      const n = await api.clearMessages(device);
      setMessages([]);
      setSnack(`已清空 ${n} 条留言`);
    } catch (err) {
      fail(err, '清空失败');
    }
  }, [api, device, fail]);

  const startRecord = useCallback(async () => {
    try {
      const perm = await AudioModule.requestRecordingPermissionsAsync();
      if (!perm.granted) {
        setSnack('需要麦克风权限');
        return;
      }
      await stream.start();
      await stream.startFileRecordingAsync({ format: 'wav', directory: 'cache' });
      setRecording(true);
    } catch (err) {
      setSnack(err instanceof Error ? err.message : '录音启动失败');
    }
  }, [stream]);

  const stopRecord = useCallback(async () => {
    if (!recording) {
      return;
    }
    setRecording(false);
    setSending(true);
    try {
      const result = await stream.stopFileRecordingAsync();
      stream.stop();
      const bytes = new Uint8Array(await new File(result.uri).arrayBuffer());
      if (bytes.length < MIN_SAMPLES) {
        setSnack('说得太短了，再按久一点');
        return;
      }
      await api.sendWav(bytes);
      setSnack('已发送，孩子在设备上拍一下就能听到');
      await refresh();
    } catch (err) {
      fail(err, '发送失败');
    } finally {
      setSending(false);
    }
  }, [api, fail, recording, refresh, stream]);

  const play = useCallback(
    async (msg: Message) => {
      setPreparing(true);
      try {
        const uri = await api.downloadAudio(msg);
        player.current?.remove();
        const p = createAudioPlayer({ uri });
        player.current = p;
        p.play();
        await api.markPlayed(msg.id);
        setMessages((prev) =>
          prev.map((m) => (m.id === msg.id ? { ...m, played_at: Date.now() } : m)),
        );
      } catch (err) {
        fail(err, '播放失败');
      } finally {
        setPreparing(false);
      }
    },
    [api, fail],
  );

  const remove = useCallback(
    async (msg: Message) => {
      try {
        await api.deleteMessage(msg.id);
        setMessages((prev) => prev.filter((m) => m.id !== msg.id));
      } catch (err) {
        fail(err, '删除失败');
      }
    },
    [api, fail],
  );

  return (
    <View style={styles.flex}>
      <Appbar.Header>
        <Appbar.Content title="留言" subtitle={device} />
        <Appbar.Action icon="refresh" onPress={() => refresh()} disabled={loading} />
        <Appbar.Action
          icon="delete-sweep"
          onPress={() => setConfirmClear(true)}
          disabled={!loggedIn || messages.length === 0}
        />
      </Appbar.Header>

      <ScrollView
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={loading} onRefresh={refresh} />}
      >
        {!loggedIn ? (
          <Card mode="elevated">
            <Card.Title title="还没有登录" subtitle="先连上家里的服务端" />
            <Card.Content>
              <Text variant="bodyMedium">
                小伴音盒的数据只在你自己的服务器上。填好地址和口令后才能收发留言。
              </Text>
            </Card.Content>
            <Card.Actions>
              <Button onPress={() => router.push('/settings')}>去设置</Button>
            </Card.Actions>
          </Card>
        ) : (
          <>
            <Card mode="elevated">
              <Card.Content style={styles.center}>
                <Pressable
                  onPressIn={startRecord}
                  onPressOut={stopRecord}
                  disabled={sending}
                  style={[
                    styles.talk,
                    {
                      backgroundColor: recording ? theme.colors.error : theme.colors.primary,
                      opacity: sending ? 0.6 : 1,
                    },
                  ]}
                >
                  {sending ? (
                    <ActivityIndicator color={theme.colors.onPrimary} />
                  ) : (
                    <Text variant="titleMedium" style={{ color: theme.colors.onPrimary }}>
                      {recording ? '松开发送…' : '按住说话'}
                    </Text>
                  )}
                </Pressable>
                <Text variant="bodySmall" style={styles.hint}>
                  按下开始录音，松手立即发送（最长 20 秒）
                </Text>
              </Card.Content>
            </Card>

            <Card mode="elevated" style={styles.gap}>
              <Card.Title title="往来留言" subtitle={`${messages.length} 条`} />
              <Card.Content>
                {loading && messages.length === 0 ? (
                  <ActivityIndicator />
                ) : messages.length === 0 ? (
                  <Text variant="bodyMedium">还没有留言</Text>
                ) : (
                  messages.map((m, i) => (
                    <View key={m.id}>
                      {i > 0 ? <Divider /> : null}
                      <List.Item
                        title={`${m.direction === 'up' ? '孩子说' : '你说'} · ${formatDuration(m.duration_ms)}`}
                        description={`${formatTime(m.created_at)}${
                          m.direction === 'up' && !m.played_at ? ' · 设备还没播' : ''
                        }`}
                        left={(props) => (
                          <List.Icon
                            {...props}
                            icon={m.played_at ? 'check-circle-outline' : 'circle-outline'}
                          />
                        )}
                        right={() => (
                          <View style={styles.actions}>
                            <IconButton
                              icon="play"
                              size={20}
                              disabled={preparing}
                              onPress={() => play(m)}
                            />
                            <IconButton
                              icon="delete-outline"
                              size={20}
                              onPress={() => remove(m)}
                            />
                          </View>
                        )}
                      />
                    </View>
                  ))
                )}
              </Card.Content>
            </Card>
          </>
        )}
      </ScrollView>

      <Portal>
        <Dialog visible={confirmClear} onDismiss={() => setConfirmClear(false)}>
          <Dialog.Icon icon="alert" />
          <Dialog.Title>清空全部留言？</Dialog.Title>
          <Dialog.Content>
            <Text variant="bodyMedium">服务端会同时删掉音频文件，不可恢复。</Text>
          </Dialog.Content>
          <Dialog.Actions>
            <Button onPress={() => setConfirmClear(false)}>取消</Button>
            <Button
              onPress={() => {
                setConfirmClear(false);
                clearAll();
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

function formatDuration(ms: number): string {
  const s = Math.max(0, Math.round((ms || 0) / 1000));
  return `0:${String(s).padStart(2, '0')}`;
}

function formatTime(ts: number): string {
  if (!ts) {
    return '';
  }
  const d = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  content: { padding: 12, paddingBottom: 40 },
  gap: { marginTop: 12 },
  center: { alignItems: 'center' },
  talk: {
    width: 200,
    height: 200,
    borderRadius: 100,
    alignItems: 'center',
    justifyContent: 'center',
    marginVertical: 16,
  },
  hint: { marginTop: 4 },
  actions: { flexDirection: 'row', alignItems: 'center' },
});
