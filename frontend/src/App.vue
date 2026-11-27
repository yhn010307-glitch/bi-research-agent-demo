<template>
  <div class="workspace-shell" @keydown.esc="navigationOpen = false">
    <button v-if="navigationOpen" class="navigation-scrim" aria-label="关闭研究导航" @click="navigationOpen = false"></button>
    <div class="workspace-navigation" :class="{ 'is-open': navigationOpen, 'is-collapsed': collapsed }">
      <WorkspaceSidebar ref="sidebarRef" :collapsed="collapsed && !navigationOpen" @toggle="toggleNavigation" @close-nav="navigationOpen = false" />
    </div>
    <main class="workspace-main">
      <div class="mobile-workspace-bar">
        <button class="icon-button" aria-label="打开研究导航" @click="navigationOpen = !navigationOpen">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
        </button>
        <span>BI Research</span>
      </div>
      <router-view v-slot="{ Component, route }">
        <component :is="Component" :key="route.fullPath" @session-updated="refreshWorkspaceSessions" />
      </router-view>
    </main>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import WorkspaceSidebar from '@/components/WorkspaceSidebar.vue'
const collapsed = ref(false)
const navigationOpen = ref(false)
const sidebarRef = ref<InstanceType<typeof WorkspaceSidebar> | null>(null)
function refreshWorkspaceSessions() {
  void sidebarRef.value?.refreshSessions()
}
function toggleNavigation() {
  if (navigationOpen.value) navigationOpen.value = false
  else collapsed.value = !collapsed.value
}
</script>

<style>
* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

html, body, #app {
  width: 100%;
  height: 100%;
}

body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  background: #181818;
  color: #e5e5e5;
}

.workspace-shell { display: flex; height: 100dvh; overflow: hidden; background: var(--work-bg); }
.workspace-navigation { width: 248px; flex: 0 0 248px; border-right: 1px solid var(--work-border); }
.workspace-navigation.is-collapsed { width: 64px; flex-basis: 64px; }
.workspace-main { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.mobile-workspace-bar, .navigation-scrim { display: none; }
.icon-button { display: inline-grid; place-items: center; padding: 8px; border-radius: 7px; color: var(--work-muted); background: transparent; }
.icon-button:hover { background: var(--work-raised); color: var(--work-text); }
@media (max-width: 900px) {
  .workspace-navigation, .workspace-navigation.is-collapsed { position: fixed; inset: 0 auto 0 0; z-index: 80; width: 248px; transform: translateX(-100%); background: var(--work-sidebar); }
  .workspace-navigation.is-open { transform: translateX(0); }
  .navigation-scrim { display: block; position: fixed; inset: 0; z-index: 70; background: #0008; }
  .mobile-workspace-bar { display: flex; align-items: center; gap: 10px; min-height: 48px; padding: 0 12px; border-bottom: 1px solid var(--work-border); font-size: 13px; color: var(--work-muted); }
}
</style>
