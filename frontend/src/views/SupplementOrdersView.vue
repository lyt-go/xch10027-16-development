<template>
  <section class="page supplement-orders-page" data-testid="supplement-orders-page">
    <header class="page-head">
      <div>
        <h2>补采工作单</h2>
        <p class="page-desc">
          采样班工作台：接收站点登记按水质空缺派发的站点补采工作单，
          凭单领取任务，只对准指定站点、监测项与缺失时段完成实际水质采集，
          送回记录后由系统对照工单校验采纳并关闭；未获采用的迟报记录可查看转向去向。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" to="/station_register" data-testid="nav-back-stations">
          前往站点登记查缺项
        </RouterLink>
      </div>
    </header>
    <SupplementPanel />
  </section>
</template>

<script setup lang="ts">
import SupplementPanel from '@/components/SupplementPanel.vue'
</script>
