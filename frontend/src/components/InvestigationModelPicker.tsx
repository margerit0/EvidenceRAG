import * as Menu from '@radix-ui/react-dropdown-menu';
import { Check, ChevronDown, ChevronRight } from 'lucide-react';
import type { Capabilities } from '../lib/model';
import { Select } from './ui';

export function InvestigationModelPicker({
  models,
  model,
  generationProvider,
  disabled,
  onSelect,
}: {
  models: Capabilities['agent_models'];
  model: string;
  generationProvider?: string;
  disabled: boolean;
  onSelect: (model: string, generationProvider?: string) => void;
}) {
  const selected = models.find((option) => option.id === model);
  const provider = selected?.generation_providers.find(
    (option) => option.id === generationProvider,
  );
  const modelLabel = selected?.name === 'DeepSeek V4.1 Flash' ? 'DeepSeek' : selected?.name;
  if (!models.some((option) => option.generation_providers.length)) {
    return (
      <Select
        label="调查模型"
        value={model}
        displayValue={modelLabel}
        side="top"
        onChange={onSelect}
        disabled={disabled}
        options={models.map((option) => ({ value: option.id, label: option.name }))}
      />
    );
  }
  return (
    <Menu.Root>
      <Menu.Trigger
        className="select-trigger investigation-model-trigger"
        aria-label="调查模型"
        disabled={disabled}
        title={provider ? `${provider.model_name} · ${provider.name}` : selected?.name}
      >
        <span>{provider ? `DeepSeek · ${provider.name}` : modelLabel}</span>
        <ChevronDown size={14} className="select-chevron" aria-hidden="true" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="select-content investigation-model-menu"
          side="top"
          align="end"
          sideOffset={6}
          collisionPadding={10}
        >
          {models.map((option) =>
            option.generation_providers.length ? (
              <Menu.Sub key={option.id}>
                <Menu.SubTrigger
                  className="select-item investigation-model-subtrigger"
                  data-selected={model === option.id || undefined}
                >
                  <span>{option.name}</span>
                  {model === option.id && <Check size={14} aria-hidden="true" />}
                  <ChevronRight size={14} aria-hidden="true" />
                </Menu.SubTrigger>
                <Menu.Portal>
                  <Menu.SubContent
                    className="select-content investigation-model-menu investigation-provider-menu"
                    sideOffset={6}
                    collisionPadding={10}
                  >
                    <Menu.RadioGroup
                      value={model === option.id ? (generationProvider ?? 'default') : ''}
                    >
                      {[
                        { id: 'default', name: '默认供应商（.env）' },
                        ...option.generation_providers,
                      ].map((supplier) => (
                        <Menu.RadioItem
                          key={supplier.id}
                          value={supplier.id}
                          className="select-item"
                          onSelect={() =>
                            onSelect(option.id, supplier.id === 'default' ? undefined : supplier.id)
                          }
                        >
                          <span>{supplier.name}</span>
                          <Menu.ItemIndicator>
                            <Check size={14} aria-hidden="true" />
                          </Menu.ItemIndicator>
                        </Menu.RadioItem>
                      ))}
                    </Menu.RadioGroup>
                  </Menu.SubContent>
                </Menu.Portal>
              </Menu.Sub>
            ) : (
              <Menu.CheckboxItem
                key={option.id}
                className="select-item"
                checked={model === option.id}
                onSelect={() => onSelect(option.id)}
              >
                <span>{option.name}</span>
                <Menu.ItemIndicator>
                  <Check size={14} aria-hidden="true" />
                </Menu.ItemIndicator>
              </Menu.CheckboxItem>
            ),
          )}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
