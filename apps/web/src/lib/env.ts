/** True in the build that runs the API inside the visitor's browser. It has no address other systems can reach. */
export const inBrowserDemo = import.meta.env.VITE_ROUTER === 'memory'
