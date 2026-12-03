import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import SupplementOrdersView from '@/views/SupplementOrdersView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 采样班补采工作单工作台：固定路径必须放在 /:moduleKey 通配路由之前
    { path: '/supplement-orders', name: 'supplement-orders', component: SupplementOrdersView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
