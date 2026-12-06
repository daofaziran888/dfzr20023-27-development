<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">海洋牧场监测管理平台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">养殖企业登记养殖区、记录水质检测与投喂数据，追踪鱼苗投放到收获的全周期。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [
  { label: "运营概览", path: "/" },
  { label: "养殖区登记", path: "/aquafarm" },
  { label: "水质检测", path: "/water_test" },
  { label: "投喂记录", path: "/feed_log" },
  { label: "鱼苗投放", path: "/fry_batch" },
  { label: "收获批次", path: "/harvest" },
  { label: "设备维护", path: "/equip_maint" },
  { label: "疫病防治", path: "/disease_ctrl" },
  { label: "环境观测", path: "/env_observe" },
  { label: "人员排班", path: "/schedule" },
  { label: "销售合同", path: "/sale_contract" },
  { label: "船只调度", path: "/ship_schedule" },
  { label: "环境评估", path: "/env_assess" },
  { label: "溯源链", path: "/trace_link" },
  { label: "巡塘记录", path: "/patrol" },
  { label: "饲料采购", path: "/feed_purchase" },
  { label: "质量检测", path: "/quality" },
  { label: "抽检样品", path: "/sampling" },
  { label: "复检交班回执", path: "/handover" },
  { label: "门岗实到样", path: "/gate" },
  { label: "排班待办", path: "/schedule_todo" },
  { label: "证照管理", path: "/certificate" },
  { label: "亲本管理", path: "/parent_fish" },
  { label: "成本核算", path: "/cost_calc" },
  { label: "合规检查", path: "/audit_check" },
]
</script>