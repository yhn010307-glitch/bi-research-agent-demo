import { createRouter, createWebHistory } from 'vue-router'
import Home from '@/views/Home.vue'
import Research from '@/views/Research.vue'

// TODO: 后续可扩展大纲编辑功能（人机协作）
// import Outline from '@/views/Outline.vue'
// import Report from '@/views/Report.vue'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/',
      name: 'home',
      component: Home
    },
    {
      path: '/research/:id',
      name: 'research',
      component: Research
    },
    // TODO: 后续可扩展大纲编辑功能（人机协作）
    // {
    //   path: '/outline/:id',
    //   name: 'outline',
    //   component: Outline
    // },
    // {
    //   path: '/report/:id',
    //   name: 'report',
    //   component: Report
    // }
  ]
})

export default router
