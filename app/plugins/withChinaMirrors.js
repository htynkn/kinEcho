/**
 * Expo config plugin：把 Gradle / Maven 下载换到国内镜像。
 *
 * 为什么需要
 * ------------------------------------------------------------------
 * `expo prebuild` 每次都重新生成 `android/`，手改 `gradle-wrapper.properties`
 * 和 `build.gradle` 下次就没了；Gradle 9.x 发行包 100+ MB、AGP/Kotlin/RN 依赖
 * 有一堆，直连 services.gradle.org / dl.google.com 在国内经常卡住。
 *
 * 做法（幂等，可以反复 prebuild）
 * ------------------------------------------------------------------
 *   1. gradle-wrapper.properties 的 distributionUrl 换成腾讯云镜像（同版本同文件名）；
 *   2. android/build.gradle 的 buildscript / allprojects 里插阿里云 Maven 镜像；
 *   3. android/settings.gradle 的 pluginManagement 里也插一份（AGP/Kotlin 插件解析）。
 *
 * 开关
 * ------------------------------------------------------------------
 * 默认开启。CI（GitHub runner 访问官方源更稳）或者想验证"官方源也能装"时：
 *   KINECHO_CN_MIRROR=0 npx expo prebuild -p android --clean
 */

const { withDangerousMod, withProjectBuildGradle, withSettingsGradle } = require('@expo/config-plugins');
const fs = require('fs');
const path = require('path');

const GRADLE_MIRROR = process.env.KINECHO_GRADLE_MIRROR || 'https://mirrors.cloud.tencent.com/gradle';

const MAVEN_MIRRORS = [
  'https://maven.aliyun.com/repository/public',
  'https://maven.aliyun.com/repository/google',
  'https://maven.aliyun.com/repository/gradle-plugin',
];

const MARK = '// kinecho:cn-mirror';

const enabled = () => process.env.KINECHO_CN_MIRROR !== '0';

const mavenLines = (indent) =>
  MAVEN_MIRRORS.map((u) => `${indent}maven { url '${u}' }`).join('\n');


function withWrapperMirror(config) {
  return withDangerousMod(config, [
    'android',
    async (cfg) => {
      const file = path.join(cfg.modRequest.platformProjectRoot, 'gradle/wrapper/gradle-wrapper.properties');
      if (!fs.existsSync(file)) {
        return cfg;
      }
      let text = fs.readFileSync(file, 'utf8');
      text = text.replace(
        /^distributionUrl=.*$/m,
        (_line, offset) => {
          const m = _line.match(/gradle-([\d.]+)-(bin|all)\.zip/);
          if (!m) {
            return _line;
          }
          return `distributionUrl=${GRADLE_MIRROR}/gradle-${m[1]}-${m[2]}.zip`;
        },
      );
      fs.writeFileSync(file, text);
      return cfg;
    },
  ]);
}

module.exports = function withChinaMirrors(config) {
  if (!enabled()) {
    return config;
  }

  config = withWrapperMirror(config);

  config = withProjectBuildGradle(config, (cfg) => {
    if (cfg.modResults.language !== 'groovy') {
      throw new Error('withChinaMirrors: build.gradle 不是 Groovy 了，需要更新这个插件');
    }
    let src = cfg.modResults.contents;
    if (!src.includes('maven.aliyun.com')) {
      // buildscript：AGP / Kotlin / RN gradle plugin 的解析
      src = src.replace(
        /(buildscript\s*\{[\s\S]*?repositories\s*\{\n)/,
        `$1${mavenLines('    ')}\n    ${MARK}\n`,
      );
      // allprojects：所有子工程的第三方依赖
      src = src.replace(
        /(allprojects\s*\{[\s\S]*?repositories\s*\{\n)/,
        `$1${mavenLines('    ')}\n    ${MARK}\n`,
      );
    }
    cfg.modResults.contents = src;
    return cfg;
  });

  config = withSettingsGradle(config, (cfg) => {
    let src = cfg.modResults.contents;
    if (!src.includes(MARK)) {
      // pluginManagement { repositories { ... } } —— 没有 repositories 就补一个块
      if (/pluginManagement\s*\{/.test(src)) {
        src = src.replace(/(pluginManagement\s*\{\n)/, `$1  repositories {\n${mavenLines('    ')}\n  }\n  ${MARK}\n`);
      } else {
        src = `pluginManagement {\n  repositories {\n${mavenLines('    ')}\n  }\n  ${MARK}\n}\n${src}`;
      }
    }
    cfg.modResults.contents = src;
    return cfg;
  });

  return config;
};
