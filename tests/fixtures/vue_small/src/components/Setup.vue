<template>
  <Panel />
</template>

<script setup lang="ts">
import { ref } from "vue";
import type { Id } from "@/types";
import { useThing } from "@/composables/useThing";
import { Panel } from "../widgets/Panel";
</script>
