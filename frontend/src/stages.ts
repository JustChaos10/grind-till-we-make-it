export const inspectionStage = 'Quality Inspection'

// Keep the display order aligned with the backend route.
export const stages = [
  {
    name: 'Molding',
    short: 'Molding',
    help: 'Molding forms parts from feedstock.',
    optional: false,
  },
  {
    name: 'Debinding',
    short: 'Debinding',
    help: 'Debinding removes binder from molded parts.',
    optional: false,
  },
  {
    name: 'Sintering',
    short: 'Sintering',
    help: 'Sintering densifies parts using heat.',
    optional: false,
  },
  {
    name: 'CNC Machining',
    short: 'CNC',
    help: 'CNC machining is optional; some parts skip this stage.',
    optional: true,
  },
  {
    name: 'Finishing',
    short: 'Finishing',
    help: 'Finishing covers final processing of parts.',
    optional: false,
  },
  {
    name: inspectionStage,
    short: 'Inspection',
    help: 'Quality inspection checks finished parts before release.',
    optional: true,
  },
]
