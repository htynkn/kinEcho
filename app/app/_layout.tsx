import React from 'react';
import { Stack } from 'expo-router';
import { MD3LightTheme, PaperProvider } from 'react-native-paper';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';

import { SettingsProvider } from '../src/state/settings';

/**
 * 全局只做三件事：SafeArea、Paper 主题（Material 3 默认配色，不自定义）、
 * 以及把设置上下文挂上去。页面样式全部用 Paper 的默认组件，不手写设计。
 */
export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <PaperProvider theme={MD3LightTheme}>
        <SettingsProvider>
          <StatusBar style="auto" />
          <Stack screenOptions={{ headerShown: false }} />
        </SettingsProvider>
      </PaperProvider>
    </SafeAreaProvider>
  );
}
