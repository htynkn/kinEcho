import React from 'react';
import { Tabs } from 'expo-router';
import { MaterialCommunityIcons } from '@expo/vector-icons';

/** 三个 Tab：听/说留言、蓝牙配置、设置（登录与配对） */
export default function TabsLayout() {
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: '#6750A4',
        tabBarLabelStyle: { fontSize: 12 },
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: '留言',
          tabBarIcon: ({ color, size }) => (
            <MaterialCommunityIcons name="message-text-outline" color={color as string} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="device"
        options={{
          title: '蓝牙配置',
          tabBarIcon: ({ color, size }) => (
            <MaterialCommunityIcons name="bluetooth" color={color as string} size={size} />
          ),
        }}
      />
      <Tabs.Screen
        name="settings"
        options={{
          title: '设置',
          tabBarIcon: ({ color, size }) => (
            <MaterialCommunityIcons name="cog-outline" color={color as string} size={size} />
          ),
        }}
      />
    </Tabs>
  );
}
