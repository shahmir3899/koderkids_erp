// ============================================
// SIDEBAR NAVIGATION COMPONENT
// ============================================
// Location: src/components/sidebar/SidebarNav.jsx

import React from 'react';
import { useLocation } from 'react-router-dom';
import { getActivePath, getMenuForRole } from '../../config/menuConfig';
import SidebarSection from './SidebarSection';

/**
 * SidebarNav Component
 * Renders all navigation sections based on user role
 *
 * @param {boolean} isOpen - Whether sidebar is expanded
 * @param {object} openDropdowns - Object tracking which dropdowns are open
 * @param {function} toggleDropdown - Callback to toggle dropdown state
 * @param {string} role - User's role
 * @param {function} onNavigate - Callback when a nav item is clicked (for mobile close)
 */
const SidebarNav = ({ isOpen, openDropdowns, toggleDropdown, role, studentSubtype, onNavigate }) => {
  // Get filtered menu sections for the current role
  const { pathname } = useLocation();
  const menuSections = getMenuForRole(role, studentSubtype);
  const activePath = getActivePath(pathname, menuSections, role);

  return (
    <nav className="sidebar-nav-scroll" aria-label="Main" style={styles.nav}>
      {Object.entries(menuSections).map(([key, section]) => (
        <SidebarSection
          key={key}
          section={section}
          isOpen={isOpen}
          openDropdowns={openDropdowns}
          toggleDropdown={toggleDropdown}
          role={role}
          activePath={activePath}
          onNavigate={onNavigate}
        />
      ))}
    </nav>
  );
};

const styles = {
  nav: {
    padding: '0.25rem 0',
    overflowY: 'auto',
    overflowX: 'hidden',
    flex: 1,
    minHeight: 0,
    scrollbarWidth: 'none', // Firefox
    msOverflowStyle: 'none', // IE/Edge
  },
};

export default SidebarNav;
