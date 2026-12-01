import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import PhotoHandoverView from '@/views/PhotoHandoverView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/photo_handover', name: 'photo-handover', component: PhotoHandoverView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
